import { useEffect, useState, type ReactNode } from 'react'
import { inline } from './markdown'
import { closeTeX, loadedKatex, loadKatex, quoteRuns, quoteTeX, renderTeX, tryTeX, type Katex } from './katexRender'

function useKatex(): Katex | null {
  const [k, setK] = useState<Katex | null>(loadedKatex)
  useEffect(() => {
    if (!k) void loadKatex().then(setK)
  }, [k])
  return k
}

/** HTML for `tex`. `open`: still streaming, so it is closed up first and a prefix that won't parse keeps the last one that did. */
function useTeXHtml(k: Katex | null, tex: string, display: boolean, open: boolean): string | null {
  const [last, setLast] = useState<string | null>(null)
  const html = !k ? null : open ? tryTeX(k, closeTeX(tex), display) : renderTeX(k, tex, display)
  if (html && html !== last) setLast(html)
  return html ?? last
}

/**
 * One LaTeX span or displayed equation in an answer. A displayed one sits in a bordered box with its citation
 * pills (`after`) at the right. Until KaTeX has loaded, space is held instead of flashing the source.
 */
export function TeX({ tex, display, after, open = false, punct }: { tex: string; display: boolean; after?: ReactNode; open?: boolean; punct?: string }) {
  const k = useKatex()
  // Closing punctuation goes inside the equation, as in print: `\text{.}` keeps the reading font and spacing.
  const html = useTeXHtml(k, punct ? `${tex}\\,\\text{${punct}}` : tex, display, open)
  if (!display) {
    return html ? <span dangerouslySetInnerHTML={{ __html: html }} /> : <span className="inline-block w-8" aria-hidden />
  }
  return (
    <span className="ad-eq">
      {html ? <span className="ad-eq-body" dangerouslySetInnerHTML={{ __html: html }} /> : <span className="ad-eq-body ad-eq-wait" aria-hidden />}
      {after && <span className="ad-eq-pills">{after}</span>}
    </span>
  )
}

/** Plain text with inline math (the suggestion line): math rendered, everything else as written. */
export function MathText({ text }: { text: string }) {
  const runs = inline(text, 0)
  if (!runs.some((r) => r.math)) return <>{text}</>
  return (
    <>
      {runs.map((r) => (r.math ? <TeX key={r.start} tex={r.text} display={false} /> : <span key={r.start}>{r.text}</span>))}
    </>
  )
}

/** A citation quote; raw LaTeX copied from a PDF's text layer is typeset, falling back to the text as written. */
export function QuoteText({ quote }: { quote: string }) {
  const k = useKatex()
  const runs = quoteRuns(quote)
  if (!k || !runs) return <>{quote}</>
  return (
    <>
      {runs.map((r, i) => {
        const tex = r.tex ? quoteTeX(k, r.text) : null
        if (!tex) return <span key={i}>{r.text}</span>
        return (
          <span key={i}>
            <span className="not-italic" dangerouslySetInnerHTML={{ __html: tex.html }} />
            {tex.rest}{' '}
          </span>
        )
      })}
    </>
  )
}
