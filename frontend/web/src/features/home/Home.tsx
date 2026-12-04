import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CircleAlert, LoaderCircle, Upload } from 'lucide-react'
import { FileIcon } from '../../components/FileIcon'
import { useRef, useState } from 'react'
import { api, type DocumentOut } from '../../lib/api'
import { ago, deletesIn, stamp } from '../../lib/time'
import { useUi } from '../../stores/ui'
import { FormatWord } from './FormatWord'
import { useUpload } from './upload'

const FIRST = 6 // recent documents shown before "Show all"

// ".docx" from the uploaded filename; empty when the title already ends with it or the file has none.
const extOf = (d: DocumentOut) => {
  const dot = d.filename.lastIndexOf('.')
  const ext = dot > 0 ? d.filename.slice(dot).toLowerCase() : ''
  return ext && !d.title.toLowerCase().endsWith(ext) ? ext : ''
}

const when = (d: DocumentOut) => `Added ${stamp(d.created_at)}` + (d.ingested_at ? ` · Ready ${stamp(d.ingested_at)}` : '')

/** The fresh area: upload a file to start a conversation, or pick one of the reader's recent documents. */
export function Home() {
  const qc = useQueryClient()
  const openSession = useUi((s) => s.openSession)
  const docs = useQuery({ queryKey: ['documents'], queryFn: api.listDocuments })
  const formats = useQuery({ queryKey: ['formats'], queryFn: api.formats, staleTime: Infinity })
  const { take, busy: uploading, error: uploadError, extensions, kinds, sizes } = useUpload()
  const picker = useRef<HTMLInputElement>(null)
  const [all, setAll] = useState(false)

  const start = useMutation({
    mutationFn: api.createSession,
    onSuccess: async (s) => {
      await qc.invalidateQueries({ queryKey: ['sessions'] })
      openSession(s.id)
    },
  })
  const error = uploadError ?? start.error?.message
  const busy = uploading || start.isPending
  const ready = (docs.data ?? []).filter((d) => d.status === 'ready').slice(0, 50)
  const shown = all ? ready : ready.slice(0, FIRST)

  return (
    <div className="h-full overflow-y-auto [scrollbar-gutter:stable]">
      <div className="mx-auto w-full max-w-[680px] px-5 pb-16 pt-10 sm:px-8 sm:pt-[12vh]">
        <h1 className="font-serif text-[clamp(1.875rem,1.35rem+2.2vw,2.75rem)] leading-[1.12] tracking-[-0.02em] text-balance text-fg">
          <span className="block">
            Ask your <FormatWord />
          </span>
          <span className="block text-muted">and see where every answer comes from.</span>
        </h1>
        <p className="mt-4 max-w-[54ch] text-[0.9375rem] leading-[1.6rem] text-muted sm:text-[1rem]">
          Every answer is pinned to the exact line it quotes. If the document doesn’t say, EveryDoc tells you so.
        </p>

        {/* The whole card opens the picker; drops are handled app-wide by <FileDrop>, so anywhere on screen works. */}
        <div className="group relative mt-8 overflow-hidden rounded-[1.25rem] border border-line bg-surface/60 transition-colors duration-200 hover:border-accent/60 hover:bg-surface has-[button:focus-visible]:border-accent has-[button:focus-visible]:ring-2 has-[button:focus-visible]:ring-accent/40 motion-reduce:transition-none sm:mt-10">
          <button
            type="button"
            onClick={() => picker.current?.click()}
            disabled={busy}
            aria-describedby="home-drop-note"
            className="flex w-full flex-col items-start gap-5 px-5 py-6 text-left focus-visible:outline-none disabled:cursor-progress sm:flex-row sm:items-center sm:gap-6 sm:px-7 sm:py-7"
          >
            <span className="grid size-12 shrink-0 place-items-center rounded-2xl bg-accent text-on-accent transition-transform duration-200 group-hover:-translate-y-0.5 motion-reduce:transition-none">
              {uploading ? <LoaderCircle size={21} className="animate-spin motion-reduce:animate-none" aria-hidden /> : <Upload size={21} aria-hidden />}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block font-serif text-[1.3125rem] leading-7 text-fg">
                {uploading ? 'Uploading…' : 'Drop a file to start'}
              </span>
              <span className="mt-0.5 block text-[0.875rem] leading-[1.375rem] text-muted">
                {uploading ? 'Your conversation opens when it’s ready.' : 'Drag it anywhere on this window, or browse your files.'}
              </span>
            </span>
            <span className="inline-flex h-10 w-full shrink-0 items-center justify-center rounded-xl bg-fg px-4 text-[0.9375rem] font-medium text-bg transition-opacity group-hover:opacity-90 sm:w-auto">
              Choose file
            </span>
          </button>

          {/* What EveryDoc reads, as a shelf of file icons rather than a sentence. */}
          <div id="home-drop-note" className="border-t border-line/80 bg-sunken/40 px-5 py-4 sm:px-7">
            <span className="sr-only">
              {kinds}, {sizes}.
            </span>
            <ul aria-hidden className="flex flex-wrap gap-x-4 gap-y-2.5">
              {(formats.data ?? []).map((f) => (
                <li key={f.label} className="flex items-center gap-1.5 text-[0.8125rem] text-muted">
                  <FileIcon format={f.name} filename={`x${f.extensions[0] ?? ''}`} size={18} />
                  {f.label.replace(/\s*\(.*\)$/, '')}
                </li>
              ))}
            </ul>
            <p aria-hidden className="mt-3 text-[0.75rem] leading-5 text-muted/80 first-letter:uppercase">
              {sizes}
            </p>
          </div>
        </div>
        <input
          ref={picker}
          type="file"
          accept={extensions.join(',')}
          hidden
          onChange={(e) => {
            take(e.target.files)
            e.target.value = '' // picking the same file again still uploads
          }}
        />

        {error && (
          <p role="alert" className="mt-3 flex gap-2.5 rounded-xl border border-danger/30 bg-danger/8 px-4 py-3 text-[0.875rem] leading-[1.375rem] text-fg">
            <CircleAlert size={16} className="mt-[3px] shrink-0 text-danger" aria-hidden />
            <span>{error}</span>
          </p>
        )}

        {ready.length > 0 && (
          <section className="mt-12 sm:mt-14" aria-labelledby="home-recent">
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
              <h2 id="home-recent" className="font-serif text-[1.125rem] text-fg">
                Recent documents
              </h2>
              <p className="text-[0.8125rem] text-muted">Pick one to start a new conversation</p>
            </div>
            <ul aria-label="Your documents" className="mt-3 -mx-2 sm:-mx-3">
              {shown.map((d) => (
                <li key={d.id}>
                  <button
                    onClick={() => start.mutate(d.id)}
                    disabled={busy}
                    title={when(d)}
                    className="group flex w-full items-center gap-3.5 rounded-xl px-2 py-2.5 text-left transition-colors hover:bg-surface disabled:cursor-progress sm:px-3"
                  >
                    <FileIcon format={d.format} filename={d.filename} size={30} className="shrink-0 transition-transform duration-150 group-hover:-translate-y-px motion-reduce:transition-none" />
                    <span className="flex min-w-0 flex-1 flex-col sm:flex-row sm:items-baseline sm:gap-4">
                      {/* The extension stays visible even when a long title truncates. */}
                      <span className="flex min-w-0 flex-1 items-baseline">
                        <span className="truncate text-fg">{d.title}</span>
                        {extOf(d) && <span className="shrink-0 text-muted">{extOf(d)}</span>}
                      </span>
                      <span className="shrink-0 text-[0.8125rem] tabular-nums text-muted">
                        {d.deletes_at ? (
                          <time dateTime={d.deletes_at} className="text-warn" title="Idle on the Free plan. Opening it keeps it.">
                            {deletesIn(d.deletes_at)}
                          </time>
                        ) : (
                          <>
                            {d.extent}
                            <span aria-hidden> · </span>
                            <time dateTime={d.created_at} aria-label={when(d)}>
                              {ago(d.created_at)}
                            </time>
                          </>
                        )}
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {ready.length > FIRST && (
              <button
                type="button"
                onClick={() => setAll((v) => !v)}
                className="mt-2 rounded-lg px-1 py-1 text-[0.875rem] text-muted underline-offset-4 hover:text-fg hover:underline"
              >
                {all ? 'Show fewer' : `Show all ${ready.length}`}
              </button>
            )}
          </section>
        )}
      </div>
    </div>
  )
}
