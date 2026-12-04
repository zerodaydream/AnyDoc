import type { DocumentOut } from '../../lib/api'
import './preparing.css'

const STAGE: Record<string, string> = {
  pending: 'Uploading',
  uploading: 'Uploading',
  uploaded: 'Checking the file',
  validating: 'Checking the file',
  queued: 'Waiting for its turn',
  processing: 'Reading the file',
  indexing: 'Indexing',
}
// The backend reports 0 until reading starts; early stages still move the bar a little so it never looks stuck.
const FLOOR: Record<string, number> = { uploaded: 0.03, validating: 0.05, queued: 0.07 }
const WHAT: Record<string, string> = { image: 'image', pptx: 'slides', xlsx: 'sheets', audio: 'transcript', video: 'video' }

/** A sheet being read: shown while a viewer's files are made during processing (`opening` = processing is done and
 * the viewer is loading them). Progress bar from the document's progress, with a sheen so long steps visibly run. */
export function ViewerPreparing({ doc, opening = false, delayed = false }: { doc: DocumentOut; opening?: boolean; delayed?: boolean }) {
  const stopped = doc.status === 'failed' || doc.status === 'cancelled'
  const what = WHAT[doc.format ?? ''] ?? 'document'
  const stage = opening ? 'Loading the preview' : (doc.stage_detail ?? STAGE[doc.status] ?? 'Preparing')
  const pct = Math.round(100 * Math.min(1, Math.max(doc.progress ?? 0, FLOOR[doc.status] ?? 0)))
  return (
    <div
      className={`ad-viewer absolute inset-0 z-10 grid place-items-center px-6 ${delayed ? 'ad-prep-delayed' : ''}`}
      role="status"
      aria-live="polite"
    >
      <div className="flex w-full max-w-[34ch] flex-col items-center text-center">
        <div className={`ad-prep-sheet ${stopped ? 'is-stopped' : ''}`} aria-hidden>
          <span className="w-[70%]" />
          <span className="w-[88%]" />
          <span className="w-[80%]" />
          <span className="w-[56%]" />
          <span className="w-[84%]" />
          <span className="w-[64%]" />
          {!stopped && <i className="ad-prep-scan" />}
        </div>
        {stopped ? (
          <p className="mt-6 font-serif text-[1.125rem] leading-7 text-fg">No preview for this file</p>
        ) : (
          <>
            <p className="mt-6 font-serif text-[1.125rem] leading-7 text-fg">
              {opening ? `Opening your ${what}` : `Preparing your ${what}`}
            </p>
            <div
              className={`ad-prep-bar mt-4 ${opening ? 'is-opening' : ''}`}
              role="progressbar"
              aria-label={opening ? 'Loading the preview' : 'Processing progress'}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={opening ? undefined : pct}
            >
              <span style={opening ? undefined : { width: `${Math.max(4, pct)}%` }} />
            </div>
            <p className="mt-2 flex w-full justify-between text-[0.8125rem] leading-5">
              <span className="text-fg/80">
                {stage}
                <span className="ad-prep-dots" aria-hidden>
                  <i>.</i>
                  <i>.</i>
                  <i>.</i>
                </span>
              </span>
              {!opening && <span className="tabular-nums text-muted">{pct}%</span>}
            </p>
            {!opening && <p className="mt-3 text-[0.8125rem] leading-5 text-muted">It appears here as soon as it’s ready.</p>}
          </>
        )}
      </div>
    </div>
  )
}
