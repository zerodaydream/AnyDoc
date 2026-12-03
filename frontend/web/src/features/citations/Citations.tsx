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

/** A verified quote as it appears in the document: clay rule, serif text, where it is. */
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
      className={`group flex w-full gap-3 rounded-lg py-2 pl-2 pr-3 text-left transition-colors ${
        active ? 'bg-surface' : 'hover:bg-surface/60'
      }`}
    >
      <span
        className={`mt-[3px] inline-flex h-[18px] min-w-[18px] shrink-0 items-center justify-center rounded-[5px] font-sans text-[0.6875rem] font-semibold tabular-nums ${
          active ? 'bg-accent text-on-accent' : low ? 'bg-warn/15 text-warn' : 'bg-accent/15 text-accent'
        }`}
      >
        {n}
      </span>
      <span className={`min-w-0 flex-1 border-l-2 pl-3 ${low ? 'border-warn/60' : 'border-accent/50'} ${ai ? 'border-dashed' : ''}`}>
        <span className="line-clamp-2 font-serif text-[0.875rem] italic leading-[1.375rem] text-fg/90">
          <QuoteText quote={citation.quote} />
        </span>
        <span className="mt-0.5 block font-sans text-[0.75rem] text-muted">
          {whereLabel(citation, true)}
          {citation.location.regions.length > 1 && `, ${citation.location.regions.length} places`}
          {citation.match === 'fuzzy' && ', close match'}
          {low && ', low-confidence text'}
          {ai && ', read by AI vision'}
        </span>
      </span>
    </button>
  )
}
