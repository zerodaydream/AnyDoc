/**
 * JSON viewer model. Parsing mirrors backend/extraction/formats/json/parse.py (parity fixture in json.test.tsx):
 * same nodes, kinds, paths and spans, with comments and trailing commas tolerated in .json and one value per line in
 * JSON Lines. Spans here are UTF-16 indices into the decoded text; backend offsets are code points (see text.ts).
 */
import { codePointIndex, lineOf, lineStarts } from '../text/text'

export type Kind = 'object' | 'array' | 'string' | 'number' | 'bool' | 'null'
export type JNode = {
  kind: Kind
  start: number
  end: number // exclusive
  parent: number // -1 for the root
  key: string | null // member name; null for array elements and the root
  index: number // position among the parent's children
  value: string // decoded string, or the source text of a number / true / false / null
  children: number[]
  depth: number
}
export type JDoc = {
  text: string
  nodes: JNode[]
  linesMode: boolean
  syntax: 'json' | 'jsonc' | 'jsonl'
  starts: number[] // line starts (UTF-16)
  toUnit: (cp: number) => number
  toCodePoint: (unit: number) => number
}

const MAX_DEPTH = 256
const WS = /[ \t\n\r]*/y
const NUMBER = /-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?/y
const IDENT = /^[A-Za-z_][A-Za-z0-9_]*$/
const CLOSE: Record<string, string> = { object: '}', array: ']' }
const ESCAPES: Record<string, string> = { '"': '"', '\\': '\\', '/': '/', b: '\b', f: '\f', n: '\n', r: '\r', t: '\t' }

export class JsonError extends Error {}

/** One member step of a path: `.name` for identifiers, else `['...']` with RFC 9535 escapes. */
export function step(key: string): string {
  if (IDENT.test(key)) return `.${key}`
  const esc = key.replace(/\\/g, '\\\\').replace(/'/g, "\\'")
  const ctl = [...esc].map((c) => (c < ' ' ? `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}` : c)).join('')
  return `['${ctl}']`
}

class Parser {
  nodes: JNode[] = []
  comments = 0
  trailing = 0
  readonly text: string
  readonly allowComments: boolean
  constructor(text: string, allowComments: boolean) {
    this.text = text
    this.allowComments = allowComments
  }

  fail(pos: number, what: string): JsonError {
    return new JsonError(`${what} at ${pos}`)
  }

  ws(pos: number): number {
    const t = this.text
    for (;;) {
      WS.lastIndex = pos
      WS.exec(t)
      pos = WS.lastIndex
      if (!this.allowComments || t[pos] !== '/') return pos
      if (t.startsWith('//', pos)) {
        const nl = t.indexOf('\n', pos)
        pos = nl < 0 ? t.length : nl
      } else if (t.startsWith('/*', pos)) {
        const close = t.indexOf('*/', pos + 2)
        if (close < 0) throw this.fail(pos, 'unclosed comment')
        pos = close + 2
      } else return pos
      this.comments++
    }
  }

  add(kind: Kind, start: number, end: number, parent: number, key: string | null): number {
    let index = 0
    let depth = 0
    if (parent >= 0) {
      const p = this.nodes[parent]
      index = p.children.length
      depth = p.depth + 1
      p.children.push(this.nodes.length)
    }
    this.nodes.push({ kind, start, end, parent, key, index, value: '', children: [], depth })
    return this.nodes.length - 1
  }

  /** Decode the string whose opening quote is at `pos`; returns [value, end after the closing quote]. */
  string(pos: number): [string, number] {
    const t = this.text
    let out = ''
    let i = pos + 1
    for (;;) {
      let j = i
      while (j < t.length) {
        const c = t.charCodeAt(j)
        if (c === 34 || c === 92 || c < 32) break
        j++
      }
      out += t.slice(i, j)
      if (j >= t.length) throw this.fail(pos, 'unterminated string')
      const c = t[j]
      if (c === '"') return [out, j + 1]
      if (c !== '\\') throw this.fail(j, 'control character')
      const e = t[j + 1]
      if (e === 'u') {
        const hex = t.slice(j + 2, j + 6)
        if (!/^[0-9a-fA-F]{4}$/.test(hex)) throw this.fail(j, 'bad \\u escape')
        out += String.fromCharCode(parseInt(hex, 16))
        i = j + 6
      } else if (e !== undefined && e in ESCAPES) {
        out += ESCAPES[e]
        i = j + 2
      } else throw this.fail(j, 'bad escape')
    }
  }

  key(pos: number, seen: Set<string>): [string, number] {
    if (this.text[pos] !== '"') throw this.fail(pos, 'expected a member name')
    const [key, end] = this.string(pos)
    seen.add(key)
    const p = this.ws(end)
    if (this.text[p] !== ':') throw this.fail(p, "expected ':'")
    return [key, this.ws(p + 1)]
  }

  value(pos: number, parent: number, key: string | null): number {
    const t = this.text
    const stack: [number, Set<string>][] = []
    for (;;) {
      if (pos >= t.length) throw this.fail(pos, 'unexpected end')
      const c = t[pos]
      if (c === '{' || c === '[') {
        const kind: Kind = c === '{' ? 'object' : 'array'
        const node = this.add(kind, pos, -1, parent, key)
        stack.push([node, new Set()])
        if (stack.length > MAX_DEPTH) throw this.fail(pos, 'too deep')
        pos = this.ws(pos + 1)
        if (t[pos] === CLOSE[kind]) {
          this.nodes[node].end = pos + 1
          stack.pop()
          pos++
        } else {
          parent = node
          key = null
          if (kind === 'object') [key, pos] = this.key(pos, stack[stack.length - 1][1])
          continue
        }
      } else if (c === '"') {
        const [s, end] = this.string(pos)
        this.nodes[this.add('string', pos, end, parent, key)].value = s
        pos = end
      } else {
        NUMBER.lastIndex = pos
        let kind: Kind
        let end: number
        if (NUMBER.exec(t)) {
          kind = 'number'
          end = NUMBER.lastIndex
        } else if (t.startsWith('true', pos) || t.startsWith('false', pos) || t.startsWith('null', pos)) {
          kind = t[pos] === 'n' ? 'null' : 'bool'
          end = pos + (t[pos] === 'f' ? 5 : 4)
        } else throw this.fail(pos, 'expected a value')
        if (end < t.length && /[\p{L}\p{N}._]/u.test(t[end])) throw this.fail(pos, 'expected a value')
        this.nodes[this.add(kind, pos, end, parent, key)].value = t.slice(pos, end)
        pos = end
      }
      while (stack.length) {
        const [node, seen] = stack[stack.length - 1]
        const close = CLOSE[this.nodes[node].kind]
        pos = this.ws(pos)
        if (t[pos] === ',') {
          pos = this.ws(pos + 1)
          if (t[pos] === close) {
            if (!this.allowComments) throw this.fail(pos, 'trailing comma')
            this.trailing++
          } else {
            parent = node
            key = null
            if (this.nodes[node].kind === 'object') [key, pos] = this.key(pos, seen)
            break
          }
        }
        if (t[pos] === close) {
          this.nodes[node].end = pos + 1
          stack.pop()
          pos++
          continue
        }
        throw this.fail(pos, `expected ',' or '${close}'`)
      }
      if (!stack.length) return pos
    }
  }
}

/** Parse decoded text. Throws JsonError for text the backend would also reject. */
export function parseJson(text: string, linesMode: boolean): JDoc {
  const p = new Parser(text, !linesMode)
  if (linesMode) {
    const root = p.add('array', 0, text.length, -1, null)
    p.nodes[root].depth = -1
    let pos = 0
    while (pos < text.length) {
      const nl = text.indexOf('\n', pos)
      const end = nl < 0 ? text.length : nl
      WS.lastIndex = pos
      WS.exec(text)
      const start = WS.lastIndex
      if (start < end) {
        const after = p.value(start, root, null)
        if (after > end || text.slice(after, end).replace(/[ \t\r]/g, '')) throw p.fail(after, 'one value per line')
      }
      pos = end + 1
    }
  } else {
    const start = p.ws(0)
    if (start >= text.length) throw p.fail(0, 'empty')
    if (p.ws(p.value(start, -1, null)) < text.length) throw p.fail(0, 'extra content')
  }
  // Depth: the JSON Lines root sits above the records, which are depth 0 like a JSON root's members' parent.
  if (linesMode) for (const n of p.nodes) if (n.parent >= 0) n.depth = p.nodes[n.parent].depth + 1
  const toUnit = codePointIndex(text)
  return {
    text,
    nodes: p.nodes,
    linesMode,
    syntax: linesMode ? 'jsonl' : p.comments || p.trailing ? 'jsonc' : 'json',
    starts: lineStarts(text),
    toUnit,
    toCodePoint: codePointOffset(text),
  }
}

/** UTF-16 index -> code-point offset (identity without astral characters). Inverse of text.ts codePointIndex. */
export function codePointOffset(text: string): (unit: number) => number {
  if (!/[\uD800-\uDFFF]/.test(text)) return (u) => u
  const before: number[] = new Array(text.length + 1)
  let cp = 0
  for (let i = 0; i < text.length; i++) {
    before[i] = cp
    const c = text.charCodeAt(i)
    if (c >= 0xd800 && c <= 0xdbff && i + 1 < text.length) before[++i] = cp // the pair's second unit: same code point
    cp++
  }
  before[text.length] = cp
  return (u) => before[Math.min(Math.max(u, 0), text.length)]
}

export function pathOf(doc: JDoc, i: number): string {
  const steps: string[] = []
  for (let n = doc.nodes[i]; n.parent >= 0; n = doc.nodes[n.parent]) steps.push(n.key !== null ? step(n.key) : `[${n.index}]`)
  return '$' + steps.reverse().join('')
}

/** 1-based line of a UTF-16 index. */
export const lineAt = (doc: JDoc, unit: number) => lineOf(doc.starts, unit) + 1

/** The node with the greatest start <= `at` (nodes are in document order). */
function lastStartingBefore(nodes: JNode[], at: number): number {
  let lo = 0
  let hi = nodes.length - 1
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (nodes[mid].start <= at) lo = mid
    else hi = mid - 1
  }
  return lo
}

export type Region = { char_start: number; char_end: number; keys?: string[] }

/**
 * The nodes a backend region names. One value: the node with exactly that span. A run of elements: the elements
 * (or, with `keys`, only those members of each element). Everything is matched by span, never by path text.
 */
export function resolveRegion(doc: JDoc, r: Region): number[] {
  const s = doc.toUnit(r.char_start)
  const e = doc.toUnit(r.char_end)
  const nodes = doc.nodes
  if (!nodes.length || e <= s) return []
  // Smallest node containing [s, e).
  let c = lastStartingBefore(nodes, s)
  while (c >= 0 && !(nodes[c].start <= s && nodes[c].end >= e)) c = nodes[c].parent
  if (c < 0) return []
  // Exact span: the deepest node with it (an element's only child may share no span; a JSON Lines record may).
  while (true) {
    const inner = nodes[c].children.find((k) => nodes[k].start === s && nodes[k].end === e)
    if (inner === undefined) break
    c = inner
  }
  const exact = nodes[c].start === s && nodes[c].end === e
  const keys = r.keys ?? []
  const elems = exact && (!keys.length || nodes[c].kind === 'object') ? [c] : nodes[c].children.filter((k) => nodes[k].start >= s && nodes[k].end <= e)
  if (!keys.length) return elems
  const want = new Set(keys)
  return elems.flatMap((el) => nodes[el].children.filter((m) => nodes[m].key !== null && want.has(nodes[m].key!)))
}

/** Container ids to expand so node i is visible. */
export function ancestors(doc: JDoc, i: number): number[] {
  const out: number[] = []
  for (let p = doc.nodes[i].parent; p >= 0; p = doc.nodes[p].parent) out.push(p)
  return out
}

/** Rows on screen: depth-first, children of expanded containers only. The root itself is a row unless it is a
 * container (its members are the top rows), as in a browser's JSON view. */
export function visibleRows(doc: JDoc, expanded: Set<number>): number[] {
  const nodes = doc.nodes
  if (!nodes.length) return []
  const root = nodes[0]
  if (root.kind !== 'object' && root.kind !== 'array') return [0]
  const out: number[] = []
  const stack = [...root.children].reverse()
  while (stack.length) {
    const i = stack.pop()!
    out.push(i)
    if (expanded.has(i)) for (let k = nodes[i].children.length - 1; k >= 0; k--) stack.push(nodes[i].children[k])
  }
  return out
}

/** Containers open at first: two levels below the root, but only objects and short arrays, and nothing inside an
 * array (elements show a preview). JSON Lines records start collapsed too. Everything else opens on a click, a
 * citation or a find. */
export function initialExpanded(doc: JDoc, maxItems = 50): Set<number> {
  const out = new Set<number>([0])
  if (doc.linesMode) return out
  doc.nodes.forEach((n, i) => {
    const small = n.kind === 'object' || n.children.length <= maxItems
    const inObject = n.parent >= 0 && (n.parent === 0 || doc.nodes[n.parent].kind === 'object')
    if (n.children.length && small && inObject && (n.depth === 1 || (n.depth === 2 && out.has(n.parent)))) out.add(i)
  })
  return out
}

/** An array of 2+ objects: the backend reads it as a table (one row per element). */
export function isTable(doc: JDoc, i: number): boolean {
  const n = doc.nodes[i]
  return n.kind === 'array' && n.children.length >= 2 && n.children.every((k) => doc.nodes[k].kind === 'object')
}

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString('en')} ${n === 1 ? one : many}`

/** How a container reads when described: "3 keys", "60 items". */
export function sizeLabel(doc: JDoc, i: number): string {
  const n = doc.nodes[i]
  return n.kind === 'object' ? plural(n.children.length, 'key') : plural(n.children.length, 'item')
}

/** A one-line glimpse of a collapsed container: its first member names, or its first values. */
export function preview(doc: JDoc, i: number, max = 60): string {
  const n = doc.nodes[i]
  let out = ''
  for (const k of n.children) {
    const c = doc.nodes[k]
    const part = n.kind === 'object' ? (c.key ?? '') : c.kind === 'string' ? JSON.stringify(c.value) : c.kind === 'object' ? '{…}' : c.kind === 'array' ? '[…]' : c.value
    const next = out ? `${out}, ${part}` : part
    if (next.length > max) return out ? `${out}, …` : `${part.slice(0, max)}…`
    out = next
  }
  return out
}

export const typeLabel: Record<Kind, string> = {
  object: 'object',
  array: 'array',
  string: 'text',
  number: 'number',
  bool: 'true/false',
  null: 'null',
}

/** Case-insensitive matches over member names and scalar values (all nodes, collapsed or not). Capped. */
export function findNodes(doc: JDoc, query: string, cap = 5000): number[] {
  const q = query.trim().toLowerCase()
  if (!q) return []
  const out: number[] = []
  for (let i = 0; i < doc.nodes.length && out.length < cap; i++) {
    const n = doc.nodes[i]
    if ((n.key !== null && n.key.toLowerCase().includes(q)) || (n.kind !== 'object' && n.kind !== 'array' && n.value.toLowerCase().includes(q))) out.push(i)
  }
  return out
}

/** Code-point span and lines of a node, for the raw view (TextViewer takes backend-style text regions). */
export function nodeTextRegion(doc: JDoc, i: number) {
  const n = doc.nodes[i]
  return {
    char_start: doc.toCodePoint(n.start),
    char_end: doc.toCodePoint(n.end),
    line_start: lineAt(doc, n.start),
    line_end: lineAt(doc, Math.max(n.start, n.end - 1)),
  }
}
