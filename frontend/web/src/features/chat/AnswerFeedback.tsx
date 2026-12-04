import { ThumbsDown, ThumbsUp } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { api, type Feedback, type FeedbackReason } from '../../lib/api'
import { ActionButton } from './MessageActions'

const REASONS: { id: FeedbackReason; label: string }[] = [
  { id: 'not_in_document', label: 'Not in the document' },
  { id: 'wrong_source', label: 'Wrong source' },
  { id: 'incomplete', label: 'Incomplete' },
  { id: 'unclear', label: 'Hard to follow' },
  { id: 'other', label: 'Something else' },
]
const THANKS_MS = 2800
const BURST = 6 // sparks around a thumbs up

type Note = 'thanks' | 'failed' | null

/** Thumbs up / down on an answer. Up says thanks; down opens an optional "what went wrong" card. Saved per answer.
 * `after` sits right after the thumbs (Copy, then the rewrite menu). */
export function AnswerFeedback({
  sessionId,
  messageId,
  initial = null,
  onSaved,
  after,
}: {
  sessionId: string
  messageId: string
  initial?: Feedback | null
  onSaved?: (f: Feedback | null) => void
  after?: ReactNode
}) {
  const [rating, setRating] = useState(initial?.rating ?? null)
  const [asking, setAsking] = useState(false)
  const [reasons, setReasons] = useState<FeedbackReason[]>([])
  const [text, setText] = useState('')
  const [note, setNote] = useState<Note>(null)
  const [pop, setPop] = useState(0) // bumps to replay the press animation
  const box = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    if (!note) return
    const t = setTimeout(() => setNote(null), THANKS_MS)
    return () => clearTimeout(t)
  }, [note])

  useEffect(() => {
    if (asking) box.current?.focus({ preventScroll: true })
  }, [asking])

  const save = async (f: Feedback | null, before: Feedback['rating'] | null) => {
    try {
      const saved = await api.rateAnswer(sessionId, messageId, f ?? { rating: null })
      onSaved?.(saved.rating ? saved : null)
      return true
    } catch {
      setRating(before)
      setAsking(false)
      setNote('failed')
      return false
    }
  }

  const press = (r: 'up' | 'down') => {
    const before = rating
    if (rating === r) {
      // Pressing the chosen thumb again takes the rating back.
      setRating(null)
      setAsking(false)
      setNote(null)
      void save(null, before)
      return
    }
    setRating(r)
    setPop((n) => n + 1)
    setReasons([])
    setText('')
    if (r === 'up') {
      setAsking(false)
      setNote('thanks')
    } else {
      setNote(null)
      setAsking(true)
    }
    void save({ rating: r, reasons: [], note: '' }, before)
  }

  const send = async () => {
    setAsking(false)
    setNote('thanks')
    if (reasons.length || text.trim()) await save({ rating: 'down', reasons, note: text.trim() }, 'down')
  }

  const skip = () => {
    setAsking(false)
    setNote('thanks')
  }

  return (
    <>
      <ActionButton label={rating === 'up' ? 'Remove rating' : 'Good answer'} pressed={rating === 'up'} onClick={() => press('up')}>
        <span key={rating === 'up' ? `up${pop}` : 'up'} className={`relative grid place-items-center ${rating === 'up' ? 'ad-thumb-up text-accent' : ''}`}>
          <ThumbsUp size={14} aria-hidden fill={rating === 'up' ? 'currentColor' : 'none'} fillOpacity={0.28} />
          {rating === 'up' && pop > 0 && (
            <span aria-hidden className="pointer-events-none absolute inset-0">
              {Array.from({ length: BURST }, (_, i) => (
                <span key={i} className="ad-spark" style={{ ['--a' as string]: `${(360 / BURST) * i - 90}deg` }} />
              ))}
            </span>
          )}
        </span>
      </ActionButton>
      <ActionButton label={rating === 'down' ? 'Remove rating' : 'Bad answer'} pressed={rating === 'down'} onClick={() => press('down')}>
        <span key={rating === 'down' ? `down${pop}` : 'down'} className={`grid place-items-center ${rating === 'down' ? 'ad-thumb-down text-fg' : ''}`}>
          <ThumbsDown size={14} aria-hidden fill={rating === 'down' ? 'currentColor' : 'none'} fillOpacity={0.28} />
        </span>
      </ActionButton>
      {after}

      <span role="status" aria-live="polite" className="ml-1.5 flex min-w-0 items-center">
        {note === 'thanks' && (
          <span className="ad-thanks inline-flex items-center gap-1.5 text-[0.8125rem] text-muted">
            <svg viewBox="0 0 16 16" className="size-3.5 text-accent" aria-hidden>
              <circle cx="8" cy="8" r="7" fill="currentColor" fillOpacity="0.14" />
              <path className="ad-thanks-tick" d="M5 8.3l2 2 4-4.3" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            Thanks for your feedback
          </span>
        )}
        {note === 'failed' && <span className="ad-thanks text-[0.8125rem] text-muted">Couldn’t save your feedback. Try again.</span>}
      </span>

      {/* The card spans the row below the buttons (the parent wraps), after anything else in the row (order-last).
          Grid rows animate its height open and shut. */}
      <div className={`order-last grid w-full transition-[grid-template-rows,opacity] duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)] ${asking ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0'}`} inert={!asking}>
        <div className="overflow-hidden">
          <form
            aria-label="What went wrong"
            onSubmit={(e) => {
              e.preventDefault()
              void send()
            }}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.preventDefault()
                skip()
              }
            }}
            className="ml-1.5 mt-2 max-w-[34rem] rounded-xl border border-line bg-surface p-3.5"
          >
            <p className="text-[0.875rem] font-medium leading-5 text-fg">
              What went wrong? <span className="font-normal text-muted">Optional</span>
            </p>
            <div className="mt-2.5 flex flex-wrap gap-1.5">
              {REASONS.map((r) => {
                const on = reasons.includes(r.id)
                return (
                  <button
                    key={r.id}
                    type="button"
                    aria-pressed={on}
                    onClick={() => setReasons((rs) => (on ? rs.filter((x) => x !== r.id) : [...rs, r.id]))}
                    className={`h-7 rounded-full border px-2.5 text-[0.7812rem] transition-[background-color,border-color,color,transform] duration-150 active:scale-95 ${
                      on ? 'border-accent/60 bg-accent/12 text-fg' : 'border-line text-muted hover:border-muted/60 hover:text-fg'
                    }`}
                  >
                    {r.label}
                  </button>
                )
              })}
            </div>
            <textarea
              ref={box}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  void send()
                }
              }}
              maxLength={2000}
              rows={2}
              aria-label="Tell us more"
              placeholder="Tell us more (optional)"
              className="mt-2.5 block max-h-40 min-h-14 w-full resize-none rounded-lg border border-line bg-bg px-2.5 py-2 text-[0.875rem] leading-5 text-fg outline-none transition-colors placeholder:text-muted focus:border-accent/50 [field-sizing:content]"
            />
            <div className="mt-2.5 flex justify-end gap-1.5">
              <button type="button" onClick={skip} className="h-8 rounded-lg px-3 text-[0.8125rem] font-medium text-fg hover:bg-line/50">
                Skip
              </button>
              <button type="submit" className="h-8 rounded-lg bg-accent px-3 text-[0.8125rem] font-medium text-on-accent hover:opacity-90">
                Send feedback
              </button>
            </div>
          </form>
        </div>
      </div>
    </>
  )
}
