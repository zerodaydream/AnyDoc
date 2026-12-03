import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, Circle, LoaderCircle } from 'lucide-react'
import { FileIcon } from '../../components/FileIcon'
import { api, type DocumentOut } from '../../lib/api'
import { useUi } from '../../stores/ui'

const STEPS: { label: string; states: string[] }[] = [
  { label: 'Uploading', states: ['pending', 'uploading'] },
  { label: 'Checking file', states: ['uploaded', 'validating', 'queued'] },
  { label: 'Reading the file', states: ['processing'] },
  { label: 'Indexing', states: ['indexing'] },
  { label: 'Ready', states: ['ready'] },
]

export function ProcessingState({ doc }: { doc: DocumentOut }) {
  const qc = useQueryClient()
  const openSession = useUi((s) => s.openSession)
  const refresh = (d: DocumentOut) => qc.setQueryData(['document', d.id], d)
  const cancel = useMutation({ mutationFn: () => api.cancel(doc.id), onSuccess: refresh })
  const retry = useMutation({ mutationFn: () => api.retry(doc.id), onSuccess: refresh })

  if (doc.status === 'failed' || doc.status === 'cancelled') {
    return (
      <div className="mx-auto max-w-[68ch] px-5 pt-[16vh]">
        <p className="font-serif text-[1.5rem] leading-8 text-fg">
          {doc.status === 'cancelled' ? 'Processing was cancelled.' : 'This document couldn’t be processed.'}
        </p>
        {doc.error && <p className="mt-2 text-[0.9375rem] text-muted">{doc.error.message}</p>}
        <div className="mt-5 flex gap-2">
          <button onClick={() => retry.mutate()} className="h-9 rounded-lg bg-accent px-3 text-on-accent hover:bg-accent-strong">
            Try again
          </button>
          <button onClick={() => openSession(null)} className="h-9 rounded-lg border border-line px-3 text-fg hover:bg-surface">
            Upload another file
          </button>
        </div>
      </div>
    )
  }

  const current = STEPS.findIndex((s) => s.states.includes(doc.status))
  return (
    <div className="mx-auto max-w-[68ch] px-5 pt-[16vh]" aria-live="polite">
      <FileIcon format={doc.format} filename={doc.filename} size={48} className="mb-4" />
      <p className="font-serif text-[1.5rem] leading-8 text-fg">Preparing {doc.title}</p>
      <ol className="mt-5 flex flex-col gap-2.5">
        {STEPS.map((s, i) => (
          <li key={s.label} className={`flex items-center gap-2.5 ${i <= current ? 'text-fg' : 'text-muted'}`}>
            {i < current ? (
              <Check size={16} className="text-accent" aria-hidden />
            ) : i === current ? (
              <LoaderCircle size={16} className="animate-spin text-accent motion-reduce:animate-none" aria-hidden />
            ) : (
              <Circle size={16} aria-hidden />
            )}
            <span>
              {s.label}
              {i === current && s.label === 'Indexing' && ` (${Math.round(doc.progress * 100)}%)`}
              {i === current && s.states.includes('processing') && <ReadingDetail doc={doc} />}
            </span>
          </li>
        ))}
      </ol>
      <button onClick={() => cancel.mutate()} disabled={cancel.isPending} className="mt-6 text-muted underline-offset-4 hover:text-fg hover:underline">
        Cancel
      </button>
    </div>
  )
}

/** What reading is doing now ("Reading scanned page 7 of 40", from extraction progress), else the file's size. */
function ReadingDetail({ doc }: { doc: DocumentOut }) {
  const live = doc.stage_detail && doc.stage_detail !== 'Reading the file' ? doc.stage_detail : null
  if (live) return <span className="text-muted"> · {live}</span>
  return doc.extent ? <> ({doc.extent})</> : null
}
