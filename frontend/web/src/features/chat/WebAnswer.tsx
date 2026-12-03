import { Globe } from 'lucide-react'
import type { WebResult } from '../../lib/api'

/**
 * Web lookup shown under a document answer. Kept visibly apart: it is not from the document and never uses the
 * document's citation pills. Only segments whose quotes the backend found in their sources arrive here.
 */
export function WebAnswer({ web, searching }: { web?: WebResult | null; searching?: string | null }) {
  if (!web && !searching) return null
  return (
    <section aria-label="From the web" className="mt-4 rounded-xl border border-line px-4 py-3 font-sans">
      <header className="flex items-center gap-2 text-[0.8125rem] text-muted">
        <Globe size={14} className="text-accent" aria-hidden />
        <span className="font-medium text-fg">From the web</span>
        <span>· not from your document</span>
        {web?.engine && <span className="ml-auto">via {web.engine}</span>}
      </header>

      {!web ? (
        <p className="mt-2 flex items-center gap-2.5 text-[0.875rem] text-muted" aria-live="polite">
          <span className="relative flex size-2">
            <span className="absolute inline-flex size-full animate-ping rounded-full bg-accent/60 motion-reduce:animate-none" />
            <span className="relative inline-flex size-2 rounded-full bg-accent" />
          </span>
          Searching the web for “{searching}”…
        </p>
      ) : web.status === 'answered' ? (
        <>
          <p className="mt-2 font-serif text-[1rem] leading-[1.6875rem] text-fg">
            {web.segments.map((s, i) => (
              <span key={i}>
                {s.text}
                {s.sources.map((n) => (
                  <a
                    key={n}
                    href={web.sources[n]?.uri}
                    target="_blank"
                    rel="noopener noreferrer nofollow"
                    title={web.sources[n]?.title}
                    className="ml-0.5 align-super font-sans text-[0.625rem] font-semibold text-accent hover:underline"
                  >
                    {n + 1}
                  </a>
                ))}{' '}
              </span>
            ))}
          </p>
          <ol className="mt-2 space-y-0.5 text-[0.75rem] text-muted">
            {web.sources.map((src, n) =>
              web.segments.some((s) => s.sources.includes(n)) ? (
                <li key={n} className="flex gap-1.5">
                  <span className="tabular-nums">{n + 1}.</span>
                  <a href={src.uri} target="_blank" rel="noopener noreferrer nofollow" className="truncate hover:text-fg hover:underline">
                    {src.title}
                    {src.domain && src.domain !== src.title ? ` · ${src.domain}` : ''}
                  </a>
                </li>
              ) : null,
            )}
          </ol>
        </>
      ) : (
        <p className="mt-2 text-[0.875rem] text-muted">
          {web.status === 'not_found'
            ? 'Couldn’t find a reliable answer on the web.'
            : (web.note ?? 'Web search is unavailable right now.')}
        </p>
      )}
    </section>
  )
}
