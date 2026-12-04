import { ScanSearch, TextQuote, X } from 'lucide-react'
import type { Picked, SavedSelection } from './store'

/** The selection a question is about: on the composer (removable, with the area's picture) or on a sent question. */
export function SelectionChip({ picked, saved, onRemove }: { picked?: Picked; saved?: SavedSelection | null; onRemove?: () => void }) {
  const label = picked?.label ?? saved?.label ?? ''
  const text = (picked?.text ?? saved?.text ?? '').replace(/\s+/g, ' ').trim()
  const area = picked ? !!picked.image : !!saved?.area
  const Icon = area ? ScanSearch : TextQuote
  const where = label ? `${area ? 'Area' : 'Selection'} on ${label}` : area ? 'Selected area' : 'Selected text'

  if (!picked) {
    return (
      <span className="mb-1.5 flex max-w-full items-start gap-1.5 border-l-2 border-accent/70 pl-2 text-[0.8125rem] leading-5 text-muted">
        <Icon size={13} aria-hidden className="mt-[3px] shrink-0 text-accent" />
        <span className="min-w-0">
          <span className="font-medium text-fg/90">{where}</span>
          {text && <span className="line-clamp-2 font-serif italic">“{text}”</span>}
        </span>
      </span>
    )
  }

  return (
    <div className="ad-ask-chip mb-2 flex items-center gap-2.5 rounded-xl border border-line bg-bg/70 p-1.5 pr-1">
      {picked.image ? (
        <img
          src={`data:image/jpeg;base64,${picked.image}`}
          alt=""
          className="ad-ask-thumb size-11 shrink-0 rounded-lg object-cover ring-1 ring-line"
        />
      ) : (
        <span className="grid size-11 shrink-0 place-items-center rounded-lg bg-accent/12 text-accent">
          <Icon size={18} aria-hidden />
        </span>
      )}
      <div className="min-w-0 flex-1">
        <p className="flex items-center gap-1.5 text-[0.75rem] font-medium leading-4 text-muted">
          <span className="size-1.5 rounded-full bg-accent" aria-hidden />
          Asking about · {where.charAt(0).toLowerCase() + where.slice(1)}
        </p>
        <p className="mt-0.5 line-clamp-2 font-serif text-[0.875rem] leading-5 text-fg">
          {text ? `“${text}”` : <span className="italic text-muted">A picture with no text: it will be read by AI vision.</span>}
        </p>
      </div>
      {onRemove && (
        <button
          type="button"
          onClick={onRemove}
          aria-label="Remove the selection"
          className="grid size-7 shrink-0 place-items-center self-start rounded-md text-muted transition-colors hover:bg-line/60 hover:text-fg"
        >
          <X size={14} aria-hidden />
        </button>
      )}
    </div>
  )
}
