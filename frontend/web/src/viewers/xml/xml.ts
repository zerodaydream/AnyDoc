/**
 * XML viewer model. Parsing mirrors backend/extraction/formats/xml/parse.py (parity fixture in xml.test.tsx): same
 * element / attribute / text nodes, paths and spans, the same refusals. Spans here are UTF-16 indices into the decoded
 * text; backend offsets are code points (see text.ts).
 */
import { codePointOffset } from '../json/json'
import { codePointIndex, lineOf, lineStarts } from '../text/text'

export type Kind = 'element' | 'attribute' | 'text'
export type XNode = {
  kind: Kind
  start: number
  end: number // exclusive
  parent: number // -1 for the root element
  name: string | null // element / attribute name as written; null for text
  index: number
  value: string // attribute value or text run, decoded (text untrimmed)
  children: number[]
  pos: number // 1-based position among same-name siblings
  many: boolean
  depth: number // root element = 0
}
export type XDoc = {
  text: string
  nodes: XNode[]
  comments: number
  doctype: boolean
  starts: number[]
  toUnit: (cp: number) => number
  toCodePoint: (unit: number) => number
  groups: Map<number, Map<string, number>> // parent -> repeated record name -> count (the backend's tables)
}

const MAX_DEPTH = 256
const WS_CHARS = ' \t\n\r'
const NAME = /[A-Za-z_:À-￿][A-Za-z0-9_:.\-·À-￿]*/uy
const WS = /[ \t\n\r]*/y
const HAS_WS = /[ \t\n\r]/
const MARKUP = /<!--[\s\S]*?-->|<\?[\s\S]*?\?>/g
const REF = /&(?:#([0-9]{1,8})|#x([0-9A-Fa-f]{1,6})|([A-Za-z_][A-Za-z0-9_.-]*));/y
const ENTITIES: Record<string, string> = {
  lt: '<',
  gt: '>',
  amp: '&',
  apos: "'",
  quot: '"',
}
const RECORD_CHARS = 3000
const LONG_TEXT = 200
const PROSE_MIN_CHARS = 400

export class XmlError extends Error {}

const isWs = (c: string | undefined) => c !== undefined && WS_CHARS.includes(c)
const stripWs = (s: string) => s.replace(/^[ \t\n\r]+|[ \t\n\r]+$/g, '')
/** Length in code points, as Python counts it. */
const cpLength = (s: string) => s.length - (s.match(/[\uD800-\uDBFF][\uDC00-\uDFFF]/g)?.length ?? 0)
const collapse = (s: string) => s.split(/\s+/).filter(Boolean).join(' ')

class Parser {
  nodes: XNode[] = []
  comments = 0
  doctype = false
  readonly text: string
  constructor(text: string) {
    this.text = text
  }

  fail(pos: number, what: string): XmlError {
    return new XmlError(`${what} at ${pos}`)
  }

  ws(pos: number): number {
    WS.lastIndex = pos
    WS.exec(this.text)
    return WS.lastIndex
  }

  name(pos: number): string | null {
    NAME.lastIndex = pos
    const m = NAME.exec(this.text)
    return m ? m[0] : null
  }

  add(kind: Kind, start: number, end: number, parent: number, name: string | null, value = ''): number {
    let index = 0
    let depth = 0
    if (parent >= 0) {
      const p = this.nodes[parent]
      index = p.children.length
      p.children.push(this.nodes.length)
      depth = p.depth + 1
    }
    this.nodes.push({
      kind,
      start,
      end,
      parent,
      name,
      index,
      value,
      children: [],
      pos: 1,
      many: false,
      depth,
    })
    return this.nodes.length - 1
  }

  comment(pos: number): number {
    const close = this.text.indexOf('-->', pos + 4)
    if (close < 0) throw this.fail(pos, 'unclosed comment')
    this.comments++
    return close + 3
  }

  pi(pos: number): number {
    const name = this.name(pos + 2)
    if (!name) throw this.fail(pos, 'expected a name')
    if (name.toLowerCase() === 'xml' && pos !== 0) throw this.fail(pos, 'misplaced declaration')
    const close = this.text.indexOf('?>', pos + 2 + name.length)
    if (close < 0) throw this.fail(pos, 'unclosed instruction')
    return close + 2
  }

  skipDoctype(pos: number): number {
    const t = this.text
    let i = pos + 9
    let quote = ''
    let depth = 0
    for (; i < t.length; i++) {
      const c = t[i]
      if (quote) {
        if (c === quote) quote = ''
      } else if (c === '"' || c === "'") quote = c
      else if (c === '[') depth++
      else if (c === ']') depth--
      else if (c === '>' && depth <= 0) break
    }
    if (i >= t.length) throw this.fail(pos, 'unclosed DOCTYPE')
    if (t.slice(pos, i).includes('<!ENTITY')) throw this.fail(pos, 'entity declarations')
    this.doctype = true
    return i + 1
  }

  misc(pos: number, prolog: boolean): number {
    const t = this.text
    for (;;) {
      pos = this.ws(pos)
      if (t.startsWith('<!--', pos)) pos = this.comment(pos)
      else if (t.startsWith('<?', pos)) pos = this.pi(pos)
      else if (prolog && t.startsWith('<!DOCTYPE', pos)) {
        if (this.doctype) throw this.fail(pos, 'second DOCTYPE')
        pos = this.skipDoctype(pos)
      } else return pos
    }
  }

  ref(pos: number): [string, number] {
    REF.lastIndex = pos
    const m = REF.exec(this.text)
    if (!m) throw this.fail(pos, 'bad reference')
    if (m[3] !== undefined) {
      if (!(m[3] in ENTITIES)) throw this.fail(pos, 'undefined entity')
      return [ENTITIES[m[3]], REF.lastIndex]
    }
    const cp = m[1] !== undefined ? parseInt(m[1], 10) : parseInt(m[2], 16)
    if (cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff) || (cp < 0x20 && cp !== 9 && cp !== 10 && cp !== 13)) throw this.fail(pos, 'bad character')
    return [String.fromCodePoint(cp), REF.lastIndex]
  }

  attrValue(start: number, end: number): string {
    const t = this.text
    const out: string[] = []
    let pos = start
    while (pos < end) {
      const amp = t.indexOf('&', pos)
      const stop = amp < 0 || amp >= end ? end : amp
      out.push(t.slice(pos, stop).replace(/[\t\n]/g, ' '))
      if (stop === end) break
      const [s, next] = this.ref(amp)
      if (next > end) throw this.fail(amp, 'reference past value')
      out.push(s)
      pos = next
    }
    return out.join('')
  }

  startTag(pos: number, parent: number, depth: number): [number, number, boolean] {
    const t = this.text
    const name = this.name(pos + 1)
    if (!name) throw this.fail(pos, 'expected element name')
    const node = this.add('element', pos, -1, parent, name)
    if (depth > MAX_DEPTH) throw this.fail(pos, 'too deep')
    let p = pos + 1 + name.length
    const seen = new Set<string>()
    for (;;) {
      const q = this.ws(p)
      if (t.startsWith('/>', q)) {
        this.nodes[node].end = q + 2
        return [node, q + 2, true]
      }
      if (t[q] === '>') return [node, q + 1, false]
      if (q >= t.length) throw this.fail(q, 'ends inside tag')
      if (q === p) throw this.fail(q, 'expected whitespace')
      const an = this.name(q)
      if (!an) throw this.fail(q, 'expected attribute name')
      if (seen.has(an)) throw this.fail(q, 'duplicate attribute')
      seen.add(an)
      let r = this.ws(q + an.length)
      if (t[r] !== '=') throw this.fail(r, "expected '='")
      r = this.ws(r + 1)
      const quote = t[r]
      if (quote !== '"' && quote !== "'") throw this.fail(r, 'unquoted value')
      const close = t.indexOf(quote, r + 1)
      if (close < 0) throw this.fail(r, 'unclosed value')
      const lt = t.indexOf('<', r + 1)
      if (lt >= 0 && lt < close) throw this.fail(lt, "'<' in value")
      this.add('attribute', q, close + 1, node, an, this.attrValue(r + 1, close))
      p = close + 1
    }
  }

  root(pos: number): number {
    const t = this.text
    const n = t.length
    const stack: number[] = []
    let runStart = -1
    let runEnd = -1
    let parts: string[] = []
    const flush = () => {
      if (runStart >= 0) {
        const value = parts.join('')
        if (stripWs(value)) {
          let s = runStart
          let e = runEnd
          while (isWs(t[s])) s++
          while (isWs(t[e - 1])) e--
          this.add('text', s, e, stack[stack.length - 1], null, value)
        }
      }
      runStart = -1
      parts = []
    }
    for (;;) {
      if (pos >= n) throw this.fail(pos, 'ends before closing tag')
      if (t[pos] === '<') {
        if (t.startsWith('</', pos)) {
          flush()
          const top = this.nodes[stack[stack.length - 1]]
          const name = this.name(pos + 2)
          if (name === null || name !== top.name) throw this.fail(pos, `expected </${top.name}>`)
          const q = this.ws(pos + 2 + name.length)
          if (t[q] !== '>') throw this.fail(q, "expected '>'")
          top.end = q + 1
          stack.pop()
          pos = q + 1
          if (!stack.length) return pos
        } else if (t.startsWith('<![CDATA[', pos)) {
          const close = t.indexOf(']]>', pos + 9)
          if (close < 0) throw this.fail(pos, 'unclosed CDATA')
          if (runStart < 0) runStart = pos
          parts.push(t.slice(pos + 9, close))
          pos = runEnd = close + 3
        } else if (t.startsWith('<!--', pos)) {
          flush()
          pos = this.comment(pos)
        } else if (t.startsWith('<?', pos)) {
          flush()
          pos = this.pi(pos)
        } else if (t.startsWith('<!', pos)) {
          throw this.fail(pos, 'declaration inside element')
        } else {
          flush()
          const [node, next, empty] = this.startTag(pos, stack.length ? stack[stack.length - 1] : -1, stack.length + 1)
          pos = next
          if (!empty) stack.push(node)
          else if (!stack.length) return pos
        }
      } else if (!stack.length) {
        throw this.fail(pos, 'expected root element')
      } else {
        if (runStart < 0) runStart = pos
        if (t[pos] === '&') {
          const [s, next] = this.ref(pos)
          parts.push(s)
          pos = next
        } else {
          let end = n
          const lt = t.indexOf('<', pos)
          const amp = t.indexOf('&', pos)
          if (lt >= 0) end = lt
          if (amp >= 0 && amp < end) end = amp
          parts.push(t.slice(pos, end))
          pos = end
        }
        runEnd = pos
      }
    }
  }
}

function positions(nodes: XNode[]) {
  for (const parent of nodes) {
    if (parent.kind !== 'element') continue
    const counts = new Map<string, number>()
    const key = (n: XNode) => (n.kind === 'text' ? '\0text' : (n.name ?? ''))
    for (const c of parent.children) {
      const n = nodes[c]
      if (n.kind === 'attribute') continue
      const k = key(n)
      counts.set(k, (counts.get(k) ?? 0) + 1)
      n.pos = counts.get(k)!
    }
    for (const c of parent.children) {
      const n = nodes[c]
      if (n.kind !== 'attribute') n.many = counts.get(key(n))! > 1
    }
  }
}

/** Parse decoded text. Throws XmlError for text the backend would also reject. */
export function parseXml(text: string): XDoc {
  const p = new Parser(text)
  let pos = p.misc(0, true)
  if (pos >= text.length) throw p.fail(pos, 'no root element')
  if (text[pos] !== '<' || text.startsWith('<!', pos) || text.startsWith('</', pos)) throw p.fail(pos, 'expected root element')
  pos = p.misc(p.root(pos), false)
  if (pos < text.length) throw p.fail(pos, 'content after root element')
  positions(p.nodes)
  const doc: XDoc = {
    text,
    nodes: p.nodes,
    comments: p.comments,
    doctype: p.doctype,
    starts: lineStarts(text),
    toUnit: codePointIndex(text),
    toCodePoint: codePointOffset(text),
    groups: new Map(),
  }
  doc.groups = findGroups(doc)
  return doc
}

// --- reading the tree ---------------------------------------------------------------------------------------------

export const attrsOf = (doc: XDoc, i: number) => doc.nodes[i].children.filter((c) => doc.nodes[c].kind === 'attribute')
export const contentOf = (doc: XDoc, i: number) => doc.nodes[i].children.filter((c) => doc.nodes[c].kind !== 'attribute')
export const elementsOf = (doc: XDoc, i: number) => doc.nodes[i].children.filter((c) => doc.nodes[c].kind === 'element')

/** Text and child elements side by side: prose with inline markup. */
export function isMixed(doc: XDoc, i: number): boolean {
  let text = false
  let elem = false
  for (const c of doc.nodes[i].children) {
    if (doc.nodes[c].kind === 'text') text = true
    else if (doc.nodes[c].kind === 'element') elem = true
  }
  return text && elem
}

/** An element holding only text (no child elements). */
export const isTextLeaf = (doc: XDoc, i: number) => doc.nodes[i].kind === 'element' && !elementsOf(doc, i).length && contentOf(doc, i).length > 0

/** Whether the source has whitespace (outside comments) between two sibling nodes: a space when reading. */
export function gapSpace(doc: XDoc, a: number, b: number): boolean {
  const gap = doc.text.slice(doc.nodes[a].end, doc.nodes[b].start)
  return HAS_WS.test(gap.includes('<') ? gap.replace(MARKUP, '') : gap)
}

/** The element's text as a reader sees it (backend Doc.text_content). */
export function textContent(doc: XDoc, i: number): string {
  const out: string[] = []
  const walk = (k: number) => {
    const n = doc.nodes[k]
    if (n.kind === 'text') {
      out.push(n.value)
      return
    }
    let prev = -1
    for (const c of contentOf(doc, k)) {
      if (prev >= 0 && gapSpace(doc, prev, c)) out.push(' ')
      walk(c)
      prev = c
    }
  }
  walk(i)
  return collapse(out.join(''))
}

export function pathOf(doc: XDoc, i: number): string {
  const steps: string[] = []
  for (let k = i; k >= 0; k = doc.nodes[k].parent) {
    const n = doc.nodes[k]
    if (n.kind === 'attribute') steps.push(`@${n.name}`)
    else {
      const base = n.kind === 'text' ? 'text()' : n.name!
      steps.push(n.many ? `${base}[${n.pos}]` : base)
    }
  }
  return '/' + steps.reverse().join('/')
}

const isNs = (n: XNode) => n.name === 'xmlns' || (n.name?.startsWith('xmlns:') ?? false)

function hasProse(doc: XDoc, e: number): boolean {
  const stack = [e]
  while (stack.length) {
    const i = stack.pop()!
    const n = doc.nodes[i]
    if (n.kind === 'text' && cpLength(stripWs(n.value)) >= LONG_TEXT) return true
    if (n.kind === 'element') {
      if (isMixed(doc, i)) return true
      stack.push(...contentOf(doc, i))
    }
  }
  return false
}

function recordLike(doc: XDoc, e: number): boolean {
  const n = doc.nodes[e]
  const fields = n.children.some((c) => doc.nodes[c].kind === 'element' || (doc.nodes[c].kind === 'attribute' && !isNs(doc.nodes[c])))
  return fields && n.end - n.start <= RECORD_CHARS && !hasProse(doc, e)
}

/** Same-name sibling elements the backend reads as tables (extractor.record_keys), by parent. */
function findGroups(doc: XDoc): Map<number, Map<string, number>> {
  const out = new Map<number, Map<string, number>>()
  doc.nodes.forEach((n, i) => {
    if (n.kind !== 'element') return
    const byName = new Map<string, number[]>()
    for (const c of elementsOf(doc, i)) {
      const name = doc.nodes[c].name!
      byName.set(name, [...(byName.get(name) ?? []), c])
    }
    for (const [name, members] of byName) {
      if (members.length < 2) continue
      if (members.filter((m) => recordLike(doc, m)).length < 0.9 * members.length) continue
      if (!out.has(i)) out.set(i, new Map())
      out.get(i)!.set(name, members.length)
    }
  })
  return out
}

/** Share of the text in prose (backend extractor.prose_share): Reading view opens by default at 0.5 and above. */
export function proseShare(doc: XDoc): number {
  let total = 0
  let prose = 0
  const stack = [0]
  while (stack.length) {
    const i = stack.pop()!
    const n = doc.nodes[i]
    if (n.kind === 'text') {
      const size = cpLength(stripWs(n.value))
      total += size
      if (cpLength(textContent(doc, n.parent)) >= LONG_TEXT) prose += size
      continue
    }
    if (n.kind === 'element' && isMixed(doc, i)) {
      const size = cpLength(textContent(doc, i))
      total += size
      prose += size
      continue
    }
    stack.push(...contentOf(doc, i))
  }
  return total < PROSE_MIN_CHARS ? 0 : prose / total
}

export const lineAt = (doc: XDoc, unit: number) => lineOf(doc.starts, unit) + 1

function lastStartingBefore(nodes: XNode[], at: number): number {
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
 * The nodes a backend region names, matched by span, never by path text. One node: the node with exactly that span.
 * A run of elements: the elements, or with `keys` only those attributes ("@id") / children of each.
 */
export function resolveRegion(doc: XDoc, r: Region): number[] {
  const s = doc.toUnit(r.char_start)
  const e = doc.toUnit(r.char_end)
  const nodes = doc.nodes
  if (!nodes.length || e <= s) return []
  let c = lastStartingBefore(nodes, s)
  while (c >= 0 && !(nodes[c].start <= s && nodes[c].end >= e)) c = nodes[c].parent
  if (c < 0) return []
  for (;;) {
    const inner = nodes[c].children.find((k) => nodes[k].start === s && nodes[k].end === e)
    if (inner === undefined) break
    c = inner
  }
  const exact = nodes[c].start === s && nodes[c].end === e
  const keys = r.keys ?? []
  if (exact && !keys.length) return [c]
  // A run: the parent's same-name children inside the span. A cell over repeated children: those children.
  const inside = nodes[c].children.filter((k) => nodes[k].kind !== 'attribute' && nodes[k].start >= s && nodes[k].end <= e)
  const elems = exact ? [c] : inside
  if (!keys.length) return elems
  return elems.flatMap((el) =>
    keys.flatMap((key) =>
      nodes[el].children.filter((m) => {
        const n = nodes[m]
        if (key.startsWith('@')) return n.kind === 'attribute' && n.name === key.slice(1)
        if (key === 'text()') return n.kind === 'text'
        return n.kind === 'element' && n.name === key
      }),
    ),
  )
}

/** The tree row a node shows on: attributes and the text of a text-only element show on their element's row. */
export function rowOf(doc: XDoc, i: number): number {
  const n = doc.nodes[i]
  if (n.kind === 'attribute') return n.parent
  if (n.kind === 'text' && !isMixed(doc, n.parent)) return n.parent
  return i
}

/** Children that are rows of their own: child elements, and text runs of mixed elements. */
export function rowChildren(doc: XDoc, i: number): number[] {
  const n = doc.nodes[i]
  if (n.kind !== 'element') return []
  return isMixed(doc, i) ? contentOf(doc, i) : elementsOf(doc, i)
}

export function ancestors(doc: XDoc, i: number): number[] {
  const out: number[] = []
  for (let p = doc.nodes[i].parent; p >= 0; p = doc.nodes[p].parent) out.push(p)
  return out
}

/** Rows on screen: depth-first from the root element, children of expanded elements only. */
export function visibleRows(doc: XDoc, expanded: Set<number>): number[] {
  if (!doc.nodes.length) return []
  const out: number[] = []
  const stack = [0]
  while (stack.length) {
    const i = stack.pop()!
    out.push(i)
    if (expanded.has(i)) {
      const kids = rowChildren(doc, i)
      for (let k = kids.length - 1; k >= 0; k--) stack.push(kids[k])
    }
  }
  return out
}

const isMember = (doc: XDoc, i: number) => {
  const n = doc.nodes[i]
  return n.parent >= 0 && !!doc.groups.get(n.parent)?.has(n.name ?? '')
}

/** Open at first: the root and two levels below it when small; long record lists stay closed and records themselves
 * show previews. */
export function initialExpanded(doc: XDoc, maxItems = 50): Set<number> {
  const out = new Set<number>([0])
  doc.nodes.forEach((n, i) => {
    if (n.kind !== 'element' || i === 0 || n.depth > 2 || !out.has(n.parent) || isMember(doc, i)) return
    const kids = rowChildren(doc, i)
    const table = tableOf(doc, i)
    if (kids.length && kids.length <= maxItems && !isMixed(doc, i) && !(table && table[1] > 10)) out.add(i)
  })
  return out
}

/** Repeated records under element i that the backend reads as a table: [name, count] of the largest group. */
export function tableOf(doc: XDoc, i: number): [string, number] | null {
  const g = doc.groups.get(i)
  if (!g) return null
  return [...g.entries()].sort((a, b) => b[1] - a[1])[0]
}

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString('en')} ${n === 1 ? one : many}`

export function sizeLabel(doc: XDoc, i: number): string {
  const kids = rowChildren(doc, i)
  if (isMixed(doc, i)) return plural(cpLength(textContent(doc, i)), 'character')
  return plural(kids.length, 'child', 'children')
}

/** A glimpse of a collapsed element: its children's names and short values, or its text. */
export function preview(doc: XDoc, i: number, max = 70): string {
  if (isMixed(doc, i)) {
    const t = textContent(doc, i)
    return t.length > max ? `${t.slice(0, max)}…` : t
  }
  let out = ''
  for (const k of elementsOf(doc, i)) {
    const part = isTextLeaf(doc, k) ? `${doc.nodes[k].name}: ${textContent(doc, k)}` : `${doc.nodes[k].name}`
    const next = out ? `${out}, ${part}` : part
    if (next.length > max) return out ? `${out}, …` : `${part.slice(0, max)}…`
    out = next
  }
  return out
}

/** Case-insensitive matches over names, attribute values and text (all nodes, collapsed or not), as rows. Capped. */
export function findNodes(doc: XDoc, query: string, cap = 5000): number[] {
  const q = query.trim().toLowerCase()
  if (!q) return []
  const out = new Set<number>()
  for (let i = 0; i < doc.nodes.length && out.size < cap; i++) {
    const n = doc.nodes[i]
    if ((n.name !== null && n.name.toLowerCase().includes(q)) || (n.kind !== 'element' && n.value.toLowerCase().includes(q))) out.add(rowOf(doc, i))
  }
  return [...out].sort((a, b) => a - b)
}

/** Code-point span and lines of a node, for the raw view. */
export function nodeTextRegion(doc: XDoc, i: number) {
  const n = doc.nodes[i]
  return {
    char_start: doc.toCodePoint(n.start),
    char_end: doc.toCodePoint(n.end),
    line_start: lineAt(doc, n.start),
    line_end: lineAt(doc, Math.max(n.start, n.end - 1)),
  }
}

// --- Reading view -------------------------------------------------------------------------------------------------

export type ReadingBlock = {
  node: number
  kind: 'heading' | 'para' | 'field'
  level: number
}
const HEADINGS = /^(title|subtitle|head|heading|h[1-6])$/
const localName = (name: string | null) => (name ?? '').split(':').pop()!.toLowerCase()

/**
 * The document as a reader sees it, in order: headings (title / head / h1–h6 elements), paragraphs (prose: mixed
 * content, or text-only elements of 40+ characters) and fields (short text-only elements, shown as "name value").
 * Section containers add depth for heading levels; attributes are left to the tree.
 */
export function readingBlocks(doc: XDoc): ReadingBlock[] {
  const out: ReadingBlock[] = []
  const stack: [number, number][] = [[0, 1]]
  while (stack.length) {
    const [i, level] = stack.pop()!
    const n = doc.nodes[i]
    if (n.kind !== 'element') continue
    if (isMixed(doc, i)) {
      out.push({ node: i, kind: 'para', level })
      continue
    }
    if (isTextLeaf(doc, i)) {
      const text = textContent(doc, i)
      const kind = HEADINGS.test(localName(n.name)) ? 'heading' : text.length >= 40 ? 'para' : 'field'
      out.push({ node: i, kind, level })
      continue
    }
    const kids = elementsOf(doc, i)
    const titled = kids.some((k) => HEADINGS.test(localName(doc.nodes[k].name)))
    for (let k = kids.length - 1; k >= 0; k--) stack.push([kids[k], titled && i !== 0 ? level + 1 : level])
  }
  return out
}

const INLINE: Record<string, string> = {
  emphasis: 'em', em: 'em', i: 'em', italic: 'em', hi: 'em', foreign: 'em', term: 'em',
  b: 'strong', strong: 'strong', bold: 'strong',
  code: 'code', literal: 'code', tt: 'code', filename: 'code', command: 'code',
  link: 'link', a: 'link', ulink: 'link', xref: 'link', ref: 'link',
} // prettier-ignore

/** Inline style for an element inside prose: emphasis, strong, code, link, or plain. */
export const inlineStyle = (doc: XDoc, i: number) => INLINE[localName(doc.nodes[i].name)] ?? 'plain'
