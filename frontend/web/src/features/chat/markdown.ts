/**
 * A small Markdown parser for answers that keeps the source offset of every text run, so segment citations,
 * retractions and the word reveal still map onto the rendered text. It covers what answers use: paragraphs,
 * headings, lists, GFM tables, code, quotes, rules, inline bold, italic, code, strikethrough and links, and LaTeX
 * math: \( \) and $ inline, \[ \], $$ and \begin{env} displayed.
 */

export type Run = {
  text: string
  start: number // source offset of text[0]; a run's characters are contiguous in the source
  strong?: boolean
  em?: boolean
  code?: boolean
  del?: boolean
  href?: string
  math?: 'inline' | 'display' // text is TeX source, without its delimiters (a \begin{env} keeps them)
  open?: boolean // math whose closer hasn't streamed in yet
  punct?: string // a displayed equation's closing punctuation ("\[ x \]."), typeset inside its box
}
export type Align = 'left' | 'center' | 'right' | null
export type ListItem = { depth: number; ordered: boolean; num: number; runs: Run[] }
export type Block =
  | { type: 'p'; runs: Run[] }
  | { type: 'h'; level: number; runs: Run[] }
  | { type: 'list'; items: ListItem[] }
  | { type: 'table'; align: Align[]; head: Run[][]; rows: Run[][][] }
  | { type: 'code'; runs: Run[] }
  | { type: 'quote'; runs: Run[] }
  | { type: 'hr' }
  | { type: 'math'; runs: Run[] }

type Line = { text: string; start: number }

const FENCE = /^\s{0,3}(```|~~~)/
const HEADING = /^\s{0,3}(#{1,6})\s+/
const LIST = /^(\s*)([-*+]|(\d{1,9})[.)])\s+/
const HR = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/
const QUOTE = /^\s{0,3}>\s?/
// A displayed equation on its own lines: \[ or $$ or \begin{env} opening the line.
const MATH_OPEN = /^\s{0,3}(\\\[|\$\$|\\begin\{([a-zA-Z*]+)\})/
const TABLE_SEP = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/

const isTableStart = (lines: Line[], i: number) =>
  lines[i].text.includes('|') && i + 1 < lines.length && lines[i + 1].text.includes('|') && TABLE_SEP.test(lines[i + 1].text)

/** Does this line start a block that ends a running paragraph? */
const startsBlock = (lines: Line[], i: number) => {
  const t = lines[i].text
  return FENCE.test(t) || HEADING.test(t) || HR.test(t) || QUOTE.test(t) || LIST.test(t) || MATH_OPEN.test(t) || isTableStart(lines, i)
}

/** Table cells of one row: [text, offset] pairs, outer pipes dropped, `\|` kept as a literal pipe. */
function cells(line: Line): Line[] {
  const out: Line[] = []
  const t = line.text
  let i = t.search(/\S/)
  if (i < 0) return out
  if (t[i] === '|') i++
  let from = i
  for (; i <= t.length; i++) {
    if (i === t.length || (t[i] === '|' && t[i - 1] !== '\\')) {
      const raw = t.slice(from, i)
      const lead = raw.length - raw.trimStart().length
      if (i < t.length || raw.trim()) out.push({ text: raw.trim(), start: line.start + from + lead })
      from = i + 1
    }
  }
  return out
}

/** Join lines of one paragraph or item into runs; a line break inside reads as a space (CommonMark soft break). */
function inlineLines(lines: Line[], partial: boolean): Run[] {
  // Math may run across lines: read the lines as one text, each break a space (offsets stay the same).
  if (lines.length > 1 && /\\[([]|\$|\\begin\{/.test(lines.map((l) => l.text).join('\n'))) {
    const joined = lines.map((l) => l.text).join(' ')
    const lead = joined.length - joined.trimStart().length
    return inline(joined.trim(), lines[0].start + lead, partial)
  }
  const runs: Run[] = []
  lines.forEach((l, k) => {
    const lead = l.text.length - l.text.trimStart().length
    const text = l.text.trim()
    if (k && runs.length) runs.push({ text: ' ', start: l.start - 1 })
    runs.push(...inline(text, l.start + lead, partial))
  })
  return runs
}

/**
 * A line of LaTeX written with no delimiters at all (models copy a block's source as is): it starts with a command,
 * holds a relation, and has no prose word outside \text{…} and command names.
 */
export const isBareTeX = (line: string) =>
  /^\\[a-zA-Z]/.test(line) &&
  /[=<>]|\\(le|ge|approx|equiv)(?![a-zA-Z])/.test(line) &&
  !/[a-zA-Z]{4,}/.test(line.replace(/\\(text|mathrm|operatorname|mbox)\s*\{[^{}]*\}/g, '').replace(/\\[a-zA-Z]+/g, ''))

type MathSpan = { display: boolean; tex: string; texAt: number; end: number; open?: boolean }

/**
 * A whole equation written inline (`\( L = -\frac{1}{K} \sum ... \)`): a relation plus a fraction, sum, product,
 * integral or limit. It is shown displayed, in its own box, as the prompt asks; symbols and short terms stay inline.
 */
export const isEquation = (tex: string) =>
  /\\(d?frac|sum|prod|int|oint|lim)(?![a-zA-Z])/.test(tex) && /(^|[^<>!=\\])=(?!=)|\\(approx|equiv|propto|leq?|geq?)(?![a-zA-Z])/.test(tex)

/**
 * A math span starting at `i`, or null. While streaming, an opener whose closer hasn't arrived yet takes the rest
 * of the text (`open`), so the equation builds up as it streams.
 * Single `$` follows Pandoc: a non-space after the opener, a non-space before the closer and no digit after it,
 * so prices ("$5 and $10") stay text.
 */
function mathAt(text: string, i: number, partial: boolean): MathSpan | null {
  const pairs: [string, string, boolean][] = [
    ['\\(', '\\)', false],
    ['\\[', '\\]', true],
    ['$$', '$$', true],
  ]
  for (const [open, close, display] of pairs) {
    if (!text.startsWith(open, i)) continue
    const end = text.indexOf(close, i + open.length)
    if (end < 0) {
      const rest = text.slice(i + open.length) // still streaming: boxed as soon as it reads as an equation
      return partial ? { display: display || isEquation(rest), tex: rest, texAt: i + open.length, end: text.length, open: true } : null
    }
    const tex = text.slice(i + open.length, end)
    if (!tex.trim()) return null
    return { display: display || isEquation(tex), tex, texAt: i + open.length, end: end + close.length }
  }
  const env = /^\\begin\{([a-zA-Z*]+)\}/.exec(text.slice(i))
  if (env) {
    const closer = `\\end{${env[1]}}`
    const end = text.indexOf(closer, i + env[0].length)
    if (end < 0) return partial ? { display: true, tex: text.slice(i), texAt: i, end: text.length, open: true } : null
    return { display: true, tex: text.slice(i, end + closer.length), texAt: i, end: end + closer.length }
  }
  if ((i === 0 || text[i - 1] === '\n') && text[i] === '\\') {
    const nl = text.indexOf('\n', i)
    const line = text.slice(i, nl < 0 ? text.length : nl)
    if (isBareTeX(line.trimEnd())) return { display: true, tex: line, texAt: i, end: i + line.length, ...(partial && nl < 0 && { open: true }) }
  }
  // "\[ … \]" whose backslashes were lost on the way ("[ \mathcal{L} = … ]"): a "[" then space and a command.
  // Its closer is the "]" that balances it ("\left[ … \right]" inside stays balanced).
  if (text[i] === '[' && text[i - 1] !== '\\' && /^\[\s+\\[a-zA-Z]/.test(text.slice(i))) {
    for (let j = i + 1, depth = 0; j <= text.length; j++) {
      if (j === text.length) return partial ? { display: true, tex: text.slice(i + 1), texAt: i + 1, end: j, open: true } : null
      if (text[j] === '[') depth++
      else if (text[j] === ']' && depth-- === 0) return { display: true, tex: text.slice(i + 1, j), texAt: i + 1, end: j + 1 }
    }
  }
  if (text[i] === '$' && /\S/.test(text[i + 1] ?? '') && text[i - 1] !== '\\') {
    for (let j = text.indexOf('$', i + 1); j > 0; j = text.indexOf('$', j + 1)) {
      if (/\s/.test(text[j - 1]) || text[j - 1] === '\\') continue
      if (/\d/.test(text[j + 1] ?? '')) return null
      const tex = text.slice(i + 1, j)
      return { display: isEquation(tex), tex, texAt: i + 1, end: j + 1 }
    }
  }
  return null
}

const SAFE_HREF = /^(https?:|mailto:)/i

/** A bare web address at the start of `s` ("https://github.com/a/b."), without the sentence punctuation after it;
 * a closing bracket stays only when the address opened one (wiki-style "Foo_(bar)"). */
export function bareUrl(s: string): string | null {
  let url = /^https?:\/\/[^\s<>"'`]+/i.exec(s)?.[0]
  if (!url) return null
  for (let cut = true; cut && url; ) {
    const last = url[url.length - 1]
    const opener = ({ ')': '(', ']': '[', '}': '{' } as Record<string, string>)[last]
    cut = /[.,;:!?'"*_~]/.test(last) || (!!opener && url.split(opener).length <= url.split(last).length - 1)
    if (cut) url = url.slice(0, -1)
  }
  return /^https?:\/\/[^/?#]+\.[^/?#]/i.test(url) ? url : null // a host with a dot, or it isn't a link
}

/**
 * Inline spans. `partial`: the text is still arriving, so an opened `**` or backtick with no closer yet styles the
 * rest (the markers never flash on screen); finished text keeps unmatched markers as written.
 */
export function inline(text: string, start: number, partial = false, style: Omit<Run, 'text' | 'start'> = {}): Run[] {
  const runs: Run[] = []
  let buf = ''
  let bufStart = start
  const flush = (at: number) => {
    if (buf) runs.push({ ...style, text: buf, start: bufStart })
    buf = ''
    bufStart = at
  }
  let i = 0
  while (i < text.length) {
    const c = text[i]
    const at = start + i
    // While streaming, a half-typed command ("\be", "\begin{ali") or a "$\..." with no closer yet is held back:
    // it is about to become math, and showing it would flash its source for a moment.
    if (partial && !style.code && (/^\\[a-zA-Z]*(\{[a-zA-Z*]*)?$/.test(text.slice(i)) || (/^\$\\/.test(text.slice(i)) && text.indexOf('$', i + 1) < 0))) {
      flush(at)
      return runs
    }
    const m = !style.code && mathAt(text, i, partial)
    if (m) {
      flush(at)
      // A sentence ending in a displayed equation ("... as \[ x \].") keeps its period with the equation, so the
      // period and the citation pills don't drop to a line of their own under the box.
      const punct = m.display && !m.open ? /^[.,;:](?=\s|$)/.exec(text.slice(m.end))?.[0] : undefined
      runs.push({ ...style, math: m.display ? 'display' : 'inline', text: m.tex, start: start + m.texAt, ...(m.open && { open: true }), ...(punct && { punct }) })
      i = m.end + (punct?.length ?? 0)
      bufStart = start + i
      continue
    }
    if (c === '\\' && /[\\`*_~[\]()#|>!$-]/.test(text[i + 1] ?? '')) {
      flush(at + 1)
      buf = text[i + 1]
      i += 2
      continue
    }
    if (c === '`' && !style.code) {
      const end = text.indexOf('`', i + 1)
      if (end > i + 1 || (end < 0 && partial && i + 1 < text.length)) {
        flush(at)
        const close = end < 0 ? text.length : end
        runs.push({ ...style, code: true, text: text.slice(i + 1, close), start: at + 1 })
        i = close + 1
        bufStart = start + i
        continue
      }
    }
    // A bare address in the text becomes a link (models and documents write them without Markdown).
    const url = !style.href && !style.code && (c === 'h' || c === 'H') && !/\w/.test(text[i - 1] ?? '') ? bareUrl(text.slice(i)) : null
    if (url) {
      flush(at)
      runs.push({ ...style, href: url, text: url, start: at })
      i += url.length
      bufStart = start + i
      continue
    }
    if (c === '[' && !style.href) {
      const m = /^\[([^\]]+)\]\(([^)\s]+)\)/.exec(text.slice(i))
      if (m && SAFE_HREF.test(m[2])) {
        flush(at)
        runs.push(...inline(m[1], at + 1, partial, { ...style, href: m[2] }))
        i += m[0].length
        bufStart = start + i
        continue
      }
    }
    const delim = text.startsWith('**', i) ? '**' : text.startsWith('__', i) ? '__' : text.startsWith('~~', i) ? '~~' : c === '*' || c === '_' ? c : ''
    const key = delim === '~~' ? 'del' : delim.length === 2 ? 'strong' : 'em'
    // Opens only before a non-space; `_` only at a word start (snake_case stays as written).
    const opens = delim && !style[key] && /\S/.test(text[i + delim.length] ?? '') && (c !== '_' || !/\w/.test(text[i - 1] ?? ''))
    if (opens) {
      let end = text.indexOf(delim, i + delim.length)
      while (end > 0 && (/\s/.test(text[end - 1]) || (delim === '*' && text[end + 1] === '*' && text.indexOf('*', end + 2) > 0))) {
        end = text.indexOf(delim, end + 1)
      }
      if (end > i + delim.length || (end < 0 && partial)) {
        flush(at)
        const close = end < 0 ? text.length : end
        runs.push(...inline(text.slice(i + delim.length, close), at + delim.length, partial, { ...style, [key]: true }))
        i = close + delim.length
        bufStart = start + i
        continue
      }
    }
    buf += c
    i++
  }
  flush(start + i)
  return runs
}

/** Parse Markdown `source` into blocks. `partial`: more text is still arriving (see `inline`). */
export function parse(source: string, partial = false): Block[] {
  const lines: Line[] = []
  let at = 0
  for (const text of source.split('\n')) {
    lines.push({ text, start: at })
    at += text.length + 1
  }
  const blocks: Block[] = []
  let i = 0
  while (i < lines.length) {
    const t = lines[i].text
    if (!t.trim()) {
      i++
      continue
    }
    if (FENCE.test(t)) {
      const fence = FENCE.exec(t)![1]
      const body: Line[] = []
      for (i++; i < lines.length && !lines[i].text.trimStart().startsWith(fence); i++) body.push(lines[i])
      i++
      const text = body.map((l) => l.text).join('\n')
      blocks.push({ type: 'code', runs: text ? [{ text, start: body[0].start, code: true }] : [] })
      continue
    }
    const mo = MATH_OPEN.exec(t)
    if (mo) {
      // A displayed equation: from its opener to the line holding its closer, read as one inline text.
      const closer = mo[1] === '\\[' ? '\\]' : mo[1] === '$$' ? '$$' : `\\end{${mo[2]}}`
      const from = i
      const body = t.slice(t.indexOf(mo[1]) + mo[1].length)
      let j = i
      if (!body.includes(closer)) for (j = i + 1; j < lines.length && !lines[j].text.includes(closer); j++);
      if (j < lines.length || partial) {
        const group = lines.slice(from, Math.min(j, lines.length - 1) + 1)
        blocks.push({ type: 'math', runs: inlineLines(group.length > 1 ? group : [lines[from]], partial) })
        i = Math.min(j, lines.length - 1) + 1
        continue
      }
    }
    const h = HEADING.exec(t)
    if (h) {
      blocks.push({ type: 'h', level: h[1].length, runs: inline(t.slice(h[0].length).replace(/\s#+\s*$/, '').trimEnd(), lines[i].start + h[0].length, partial) })
      i++
      continue
    }
    if (HR.test(t)) {
      blocks.push({ type: 'hr' })
      i++
      continue
    }
    if (isTableStart(lines, i)) {
      const align: Align[] = cells(lines[i + 1]).map(({ text: s }) =>
        s.startsWith(':') && s.endsWith(':') ? 'center' : s.endsWith(':') ? 'right' : s.startsWith(':') ? 'left' : null,
      )
      const row = (l: Line) => cells(l).map((c) => inline(c.text, c.start, partial))
      const head = row(lines[i])
      const rows: Run[][][] = []
      for (i += 2; i < lines.length && lines[i].text.trim() && lines[i].text.includes('|'); i++) rows.push(row(lines[i]))
      blocks.push({ type: 'table', align, head, rows })
      continue
    }
    if (QUOTE.test(t)) {
      const body: Line[] = []
      for (; i < lines.length && QUOTE.test(lines[i].text); i++) {
        const m = QUOTE.exec(lines[i].text)![0]
        body.push({ text: lines[i].text.slice(m.length), start: lines[i].start + m.length })
      }
      blocks.push({ type: 'quote', runs: inlineLines(body, partial) })
      continue
    }
    if (LIST.test(t)) {
      const items: ListItem[] = []
      const base = LIST.exec(t)![1].length
      while (i < lines.length) {
        const m = LIST.exec(lines[i].text)
        if (!m) break
        const body: Line[] = [{ text: lines[i].text.slice(m[0].length), start: lines[i].start + m[0].length }]
        // Continuation lines: indented, or plain text right under the item (a lazy line); a blank line ends the list.
        for (i++; i < lines.length && lines[i].text.trim() && !LIST.test(lines[i].text) && !startsBlock(lines, i); i++) body.push(lines[i])
        items.push({ depth: Math.max(0, Math.floor((m[1].length - base) / 2)), ordered: !!m[3], num: m[3] ? Number(m[3]) : 0, runs: inlineLines(body, partial) })
      }
      blocks.push({ type: 'list', items })
      continue
    }
    const body: Line[] = []
    for (; i < lines.length && lines[i].text.trim() && !(body.length && startsBlock(lines, i)); i++) body.push(lines[i])
    blocks.push({ type: 'p', runs: inlineLines(body, partial) })
  }
  return blocks
}

type Kind = 'prose' | 'table' | 'list' | 'other'
const kindOf = (line: string): Kind =>
  /^\s*\|/.test(line) ? 'table' : LIST.test(line) && !HR.test(line) ? 'list' : HEADING.test(line) || FENCE.test(line) || QUOTE.test(line) || MATH_OPEN.test(line) ? 'other' : 'prose'

/**
 * Join answer segments into one Markdown source. Prose segments run on with a space; consecutive rows or items
 * share a line break; anything else gets a blank line, so a table or list never swallows the sentence after it.
 */
export function joinSegments(texts: string[]): { source: string; starts: number[] } {
  let source = ''
  const starts: number[] = []
  let prev = ''
  for (const text of texts) {
    if (prev && text) {
      const a = kindOf(prev.trimEnd().split('\n').pop() ?? '')
      const b = kindOf(text.trimStart().split('\n')[0])
      const want = a === 'prose' && b === 'prose' ? 0 : a === b && a !== 'other' ? 1 : 2
      const have = (/\s*$/.exec(prev)![0].match(/\n/g)?.length ?? 0) + (/^\s*/.exec(text)![0].match(/\n/g)?.length ?? 0)
      if (want === 0) source += /\s$/.test(prev) || /^\s/.test(text) ? '' : ' '
      else source += '\n'.repeat(Math.max(0, want - have))
    }
    starts.push(source.length)
    source += text
    if (text) prev = text
  }
  return { source, starts }
}

/**
 * While text is still arriving, hold back what would flash as the wrong thing: a table row until its line is
 * complete, a table until its separator row arrived, and a bare list or heading marker.
 */
export function stableCut(source: string): string {
  let end = source.length
  const lastNl = source.lastIndexOf('\n')
  const last = source.slice(lastNl + 1)
  if (/^\s*\|/.test(last) || /^\s*([-*+]|\d{1,9}[.)]|#{1,6}|>)?\s*$/.test(last)) end = lastNl + 1
  // A table needs its header and separator rows before it shows at all.
  const lines = source.slice(0, end).split('\n')
  if (lines[lines.length - 1] === '') lines.pop()
  let k = lines.length
  while (k > 0 && /^\s*\|/.test(lines[k - 1])) k--
  const pipeRows = lines.length - k
  if (pipeRows > 0 && (pipeRows < 2 || !TABLE_SEP.test(lines[k + 1]))) {
    // Back up to the start of the pipe rows (a paragraph line right before the header can be its header too).
    end = lines.slice(0, k).reduce((n, l) => n + l.length + 1, 0)
  }
  return source.slice(0, Math.max(0, end))
}
