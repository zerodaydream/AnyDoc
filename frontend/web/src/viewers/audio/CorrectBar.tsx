import { useEffect, useMemo, useState } from 'react'
import type { CorrectionEdit } from '../../lib/api'
import { replaceAll, type View } from './audio'

/** Shown in Correct mode under the player: what correcting does, find-and-replace across the transcript, the
 * number of corrections with undo-all, and the last problem saving. */
export function CorrectBar({
  view,
  count,
  busy,
  notice,
  onReplace,
  onUndoAll,
}: {
  view: View
  count: number
  busy: boolean
  notice: string | null
  onReplace: (edits: CorrectionEdit[]) => void
  onUndoAll: () => void
}) {
  const [find, setFind] = useState('')
  const [to, setTo] = useState('')
  const [confirm, setConfirm] = useState(false)
  const edits = useMemo(() => (find.trim() && to.trim() ? replaceAll(view, find, to) : []), [view, find, to])
  useEffect(() => {
    if (!confirm) return
    const t = setTimeout(() => setConfirm(false), 3000)
    return () => clearTimeout(t)
  }, [confirm])

  return (
    <div className="ad-aud-correct" role="region" aria-label="Correct the transcript">
      <p className="text-[0.8125rem] leading-5 text-muted">
        Click a word, or select several, to fix what the recogniser misheard. Click a speaker to name them. Search,
        answers and citations use your corrections; the recording itself never changes.
      </p>
      <form
        className="mt-2 flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (!edits.length) return
          onReplace(edits)
          setFind('')
          setTo('')
        }}
      >
        <input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Replace…" aria-label="Words to replace" className="ad-aud-field" />
        <input value={to} onChange={(e) => setTo(e.target.value)} placeholder="with…" aria-label="Replace with" className="ad-aud-field" />
        <button type="submit" className="ad-aud-action" disabled={busy || !edits.length}>
          {find.trim() && to.trim() ? `Replace ${edits.length === 1 ? '1 match' : `${edits.length} matches`}` : 'Replace all'}
        </button>
        <span className="ml-auto flex items-center gap-2 text-[0.8125rem] text-muted">
          {count === 0 ? 'No corrections yet' : count === 1 ? '1 correction' : `${count} corrections`}
          {count > 0 && (
            <button
              type="button"
              className={`ad-aud-action ${confirm ? 'is-danger' : ''}`}
              disabled={busy}
              onClick={() => {
                if (!confirm) return setConfirm(true)
                setConfirm(false)
                onUndoAll()
              }}
            >
              {confirm ? 'Undo all corrections?' : 'Undo all'}
            </button>
          )}
        </span>
      </form>
      {notice && (
        <p role="alert" className="mt-1.5 text-[0.8125rem] text-danger">
          {notice}
        </p>
      )}
    </div>
  )
}
