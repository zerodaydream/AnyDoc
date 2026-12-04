import { Check, Copy, Pencil } from 'lucide-react'
import { SelectionChip } from '../selection/SelectionChip'
import type { SavedSelection } from '../selection/store'
import { useEffect, useRef, useState, type ReactNode, type Ref } from 'react'
import { Tooltip } from '../../components/ui/Tooltip'
import type { RewriteStyle } from '../../lib/api'
import { REWRITES } from './rewrites'

/** Small icon button for message actions, with a tooltip. `pressed` marks a toggle (thumbs up/down). */
export function ActionButton({ label, onClick, pressed, children }: { label: string; onClick: () => void; pressed?: boolean; children: ReactNode }) {
  return (
    <Tooltip content={label}>
      <button
        type="button"
        onClick={onClick}
        aria-label={label}
        aria-pressed={pressed}
        className="grid size-7 place-items-center rounded-md text-muted transition-colors hover:bg-surface hover:text-fg focus-visible:outline-2 focus-visible:outline-accent"
      >
        {children}
      </button>
    </Tooltip>
  )
}

/** Copies `text`; the icon turns into a check for a moment. */
export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!copied) return
    const t = setTimeout(() => setCopied(false), 1600)
    return () => clearTimeout(t)
  }, [copied])
  return (
    <ActionButton
      label={copied ? 'Copied' : label}
      onClick={() => void navigator.clipboard?.writeText(text).then(() => setCopied(true), () => undefined)}
    >
      {copied ? <Check size={14} className="text-accent" aria-hidden /> : <Copy size={14} aria-hidden />}
    </ActionButton>
  )
}

/** A question in the conversation. Hover (or focus) shows Copy and, when allowed, Edit. Editing swaps the bubble
 * for a box: Enter or Save asks the edited question in its place, Esc or Cancel keeps it as it was. A question asked
 * again in a `style` shows that style above its text and can't be edited. */
export function UserTurn({
  text,
  ref,
  onEdit,
  style,
  selection,
}: {
  text: string
  ref?: Ref<HTMLDivElement>
  onEdit?: (text: string) => void
  style?: RewriteStyle
  selection?: SavedSelection | null
}) {
  const asked = REWRITES.find((r) => r.style === style)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(text)
  const box = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    if (!editing) return
    const el = box.current
    el?.focus()
    el?.setSelectionRange(el.value.length, el.value.length)
  }, [editing])

  const save = () => {
    const q = draft.trim()
    if (!q || !onEdit) return
    setEditing(false)
    onEdit(q)
  }

  if (editing) {
    return (
      <div ref={ref} className="flex justify-end">
        <div className="w-full rounded-2xl border border-line bg-surface px-3 pb-2.5 pt-3 focus-within:border-accent/50">
          <textarea
            ref={box}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.preventDefault()
                setEditing(false)
              } else if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                save()
              }
            }}
            aria-label="Edit your question"
            rows={1}
            className="block max-h-60 min-h-7 w-full resize-none bg-transparent px-1 text-[0.9375rem] leading-6 text-fg outline-none [field-sizing:content]"
          />
          <div className="mt-2 flex items-center justify-between gap-3">
            <p className="text-[0.75rem] leading-4 text-muted">The answers after this question will be replaced.</p>
            <div className="flex shrink-0 gap-1.5">
              <button
                type="button"
                onClick={() => setEditing(false)}
                className="h-8 rounded-lg px-3 text-[0.8125rem] font-medium text-fg hover:bg-line/50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={save}
                disabled={!draft.trim()}
                className="h-8 rounded-lg bg-accent px-3 text-[0.8125rem] font-medium text-on-accent hover:opacity-90 disabled:opacity-40"
              >
                Save
              </button>
            </div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div ref={ref} className="group flex flex-col items-end">
      <p className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-surface px-4 py-2.5 text-[0.9375rem] leading-6 text-fg">
        {asked && (
          <span className="mb-0.5 flex items-center gap-1.5 text-[0.8125rem] font-medium leading-5 text-accent">
            <asked.Icon size={13} aria-hidden />
            {asked.label}
            <span className="sr-only">:</span>
          </span>
        )}
        {selection && <SelectionChip saved={selection} />}
        <span className={asked ? 'text-muted' : undefined}>{text}</span>
      </p>
      <div className="mt-1 flex gap-0.5 opacity-0 transition-opacity duration-150 focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100">
        <CopyButton text={text} />
        {onEdit && !asked && !selection && (
          <ActionButton
            label="Edit"
            onClick={() => {
              setDraft(text)
              setEditing(true)
            }}
          >
            <Pencil size={14} aria-hidden />
          </ActionButton>
        )}
      </div>
    </div>
  )
}
