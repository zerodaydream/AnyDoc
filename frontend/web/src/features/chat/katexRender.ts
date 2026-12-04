/** KaTeX for answer math, loaded on first use. Model output is untrusted: trust off, so no \href, \url or HTML. */

export type Katex = typeof import('katex').default
let katex: Katex | null = null
let loading: Promise<Katex> | null = null
const cache = new Map<string, string>()

export const loadedKatex = () => katex

export function loadKatex(): Promise<Katex> {
  loading ??= Promise.all([import('katex'), import('katex/dist/katex.min.css')]).then(([m]) => (katex = m.default))
  return loading
}

/** Drop `\label{…}`: KaTeX has no cross-references and would print it in red. A half-streamed one goes too. */
export const stripLabels = (tex: string) => tex.replace(/\\label\s*(\{[^{}]*\}?)?/g, '')

/** KaTeX HTML for `tex`, memoised: answers re-render on every streamed word. */
export function renderTeX(k: Katex, tex: string, display: boolean): string {
  const key = `${display ? 'D' : 'I'}${tex}`
  let html = cache.get(key)
  if (html === undefined) {
    html = k.renderToString(stripLabels(tex), { displayMode: display, throwOnError: false, trust: false, strict: 'ignore', output: 'htmlAndMathml' })
    if (cache.size > 500) cache.clear()
    cache.set(key, html)
  }
  return html
}

/** Does this answer text hold math? Used to fetch KaTeX as soon as the first opener streams in. */
export const hasMath = (s: string) => /\\\(|\\\[|\$\$|\\begin\{|\$\S/.test(s)

/**
 * A document quote that carries raw LaTeX (from a PDF's text layer): the prose before its first command, and the
 * rest flattened to one line (alignment marks and row breaks dropped) for a compact citation card. Null: no LaTeX.
 */
export function quoteParts(quote: string): { prose: string; tex: string } | null {
  let at = quote.search(/\\(begin|frac|mathcal|mathbf|mathrm|sum|int|prod|text|left|hat|tilde|bar|lambda|alpha|beta|theta|sigma|log|exp|cdot|times|sqrt)\b/)
  if (at < 0) return null
  // A quote cut mid-formula ("{L}_{\text {CE}}"): the TeX starts at the first of the TeX-looking words before it.
  for (let m; (m = /(\S+)\s*$/.exec(quote.slice(0, at))) && /[{}_^\\&=]/.test(m[1]); ) at -= m[0].length
  const tex = quote
    .slice(at)
    .replace(/\\(begin|end)\s*\{(aligned|align\*?|gathered|split|equation\*?)\}/g, '')
    .replace(/\\\\/g, ' ')
    .replace(/&/g, '')
    .trim()
  return tex ? { prose: quote.slice(0, at), tex } : null
}

/**
 * Unfinished TeX made parseable: a half-typed command or dangling `_ ^ & \\` dropped, then open groups, `\left`s and
 * `\begin{env}`s closed in order (a stray leading `}` gets its `{`). Used for streaming equations and cut quotes.
 */
export function closeTeX(tex: string): string {
  const t = tex
    .replace(/\\(begin|end)\{[a-zA-Z*]*$/, '')
    .replace(/(\\\\|[_^&])\s*$/, '')
    .replace(/\\[a-zA-Z]*$/, '')
  const open: string[] = []
  let lead = ''
  const re = /\\begin\{([a-zA-Z*]+)\}|\\end\{[a-zA-Z*]+\}|\\left(?![a-zA-Z])|\\right(?![a-zA-Z])|\\.|[{}]/g
  for (let m; (m = re.exec(t)); ) {
    const s = m[0]
    if (s === '{' || s.startsWith('\\left') || m[1]) open.push(s === '{' ? '}' : m[1] ? `\\end{${m[1]}}` : '\\right.')
    else if (s === '}' || s.startsWith('\\right') || s.startsWith('\\end{')) {
      if (open.length) open.pop()
      else if (s === '}') lead += '{'
    }
  }
  return lead + t + open.reverse().join('')
}

/** KaTeX HTML, or null when the TeX doesn't parse. */
export function tryTeX(k: Katex, tex: string, display = false): string | null {
  try {
    return k.renderToString(stripLabels(tex), { displayMode: display, throwOnError: true, trust: false, strict: 'ignore', output: 'html' })
  } catch {
    return null
  }
}

/** A cut quote's TeX: closed, and if it still fails, trimmed word by word from the end. Null: show it as written. */
export function quoteTeX(k: Katex, tex: string): string | null {
  for (let t = tex, n = 0; t && n < 8; n++, t = t.replace(/\s*\S+$/, '')) {
    const html = tryTeX(k, closeTeX(t))
    if (html) return html
  }
  return null
}
