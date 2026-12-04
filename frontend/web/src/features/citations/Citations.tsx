import { QuoteText } from '../chat/TeX'
import { whereLabel, type Citation } from '../../lib/api'
import { useUi } from '../../stores/ui'

const isLow = (c: Citation) => c.flags.includes('low_confidence')
// An AI vision reading (picture, handwriting, signature): marked with a dashed edge, never shown as printed text.
const isAi = (c: Citation) => c.flags.includes('ai_vision')
const AI_TITLE = 'Read by AI from a picture: check the original'

/** Numbered clay pill in the answer text; the same numeral is pinned in the page margin when active. */
export function CitationMark({ id, n, citation }: { id: string; n: number; citation: Citation }) {
  const activate = useUi((s) => s.activate)
  const active = useUi((s) => s.active?.key === `${id}:${n}`)
  const low = isLow(citation)
  const ai = isAi(citation)
  return (
    <button
      type="button"
      onClick={() => activate(`${id}:${n}`, n, citation)}
      aria-label={`Citation ${n}, ${whereLabel(citation)}${ai ? ', read by AI vision' : ''}`}
      aria-pressed={active}
      title={ai ? AI_TITLE : low ? 'Low-confidence text: check the original' : whereLabel(citation, true)}
      className={`mx-[3px] inline-flex h-[18px] min-w-[18px] -translate-y-[2px] items-center justify-center rounded-[5px] px-1 align-middle font-sans text-[0.6875rem] font-semibold leading-none tabular-nums transition-colors ${
        active
          ? low
            ? 'bg-warn text-on-accent'
            : 'bg-accent text-on-accent'
          : low
            ? 'bg-warn/15 text-warn ring-1 ring-warn/40 hover:bg-warn/25'
            : 'bg-accent/15 text-accent hover:bg-accent/25'
      } ${ai ? 'outline-1 outline-offset-1 outline-dashed outline-current/60' : ''}`}
    >
      {n}
    </button>
  )
}

/**
 * A verified quote as it appears in the document: clay rule, serif text, where it is. Laid out like a printed book's
 * margin: the numeral hangs in the answer's gutter (under the mark), the quote lines up with the answer text and the
 * place sits at the right edge on wide screens.
 */
export function SourceQuote({ id, n, citation }: { id: string; n: number; citation: Citation }) {
  const activate = useUi((s) => s.activate)
  const active = useUi((s) => s.active?.key === `${id}:${n}`)
  const low = isLow(citation)
  const ai = isAi(citation)
  return (
    <button
      type="button"
      onClick={() => activate(`${id}:${n}`, n, citation)}
      title={ai ? AI_TITLE : undefined}
      className={`group grid w-full grid-cols-[var(--ad-gutter)_minmax(0,1fr)] rounded-lg py-1.5 pr-3 text-left transition-colors sm:grid-cols-[var(--ad-gutter)_minmax(0,1fr)_auto] ${
        active ? 'bg-surface' : 'hover:bg-surface/60'
      }`}
    >
      <span
        className={`mr-3.5 mt-[3px] inline-flex h-[18px] min-w-[18px] items-center justify-center justify-self-end rounded-[5px] px-1 font-sans text-[0.6875rem] font-semibold tabular-nums ${
          active ? 'bg-accent text-on-accent' : low ? 'bg-warn/15 text-warn' : 'bg-accent/15 text-accent'
        }`}
      >
        {n}
      </span>
      <span className={`min-w-0 border-l-2 pl-3 ${low ? 'border-warn/60' : 'border-accent/50'} ${ai ? 'border-dashed' : ''}`}>
        <span className="line-clamp-2 font-serif text-[0.875rem] italic leading-[1.375rem] text-fg/90">
          <QuoteText quote={citation.quote} />
        </span>
        {(() => {
          const notes = [
            citation.location.regions.length > 1 && `${citation.location.regions.length} places`,
            citation.match === 'fuzzy' && 'close match',
            low && 'low-confidence text',
            ai && 'read by AI vision',
          ].filter(Boolean)
          // On wide screens the place moves to the right edge; only the notes stay under the quote.
          return (
            <>
              <span className="mt-0.5 block font-sans text-[0.75rem] text-muted sm:hidden">{[whereLabel(citation, true), ...notes].join(', ')}</span>
              {notes.length > 0 && <span className="mt-0.5 hidden font-sans text-[0.75rem] text-muted sm:block">{notes.join(', ')}</span>}
            </>
          )
        })()}
      </span>
      <span className="hidden whitespace-nowrap pl-4 pt-[3px] font-sans text-[0.75rem] leading-[1.125rem] text-muted group-hover:text-fg/80 sm:block">
        {whereLabel(citation, true)}
      </span>
    </button>
  )
}
