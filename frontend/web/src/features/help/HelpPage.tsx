import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, FileUp } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { FileIcon } from '../../components/FileIcon'
import { api, type FormatHelp } from '../../lib/api'
import { useUi } from '../../stores/ui'

/** Help: what EveryDoc reads and how, one entry per format this server accepts now. The text comes from
 * backend/help.json through GET /api/help, so a format turned off in the config disappears here too. */
export function HelpPage() {
  const openHelp = useUi((s) => s.openHelp)
  const help = useQuery({ queryKey: ['help'], queryFn: api.help, staleTime: 60_000 })
  const scroller = useRef<HTMLDivElement>(null)
  const [current, setCurrent] = useState<string | null>(null)
  const formats = help.data?.formats ?? []

  // The index follows the entry being read.
  useEffect(() => {
    const root = scroller.current
    if (!root || !formats.length || typeof IntersectionObserver === 'undefined') return
    const io = new IntersectionObserver(
      (seen) => {
        const top = seen.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0]
        if (top) setCurrent(top.target.id.replace('help-', ''))
      },
      { root, rootMargin: '0px 0px -70% 0px' },
    )
    root.querySelectorAll('article[id^="help-"]').forEach((el) => io.observe(el))
    return () => io.disconnect()
  }, [formats.length])

  const go = (name: string) => {
    const el = scroller.current?.querySelector<HTMLElement>(`#help-${name}`)
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    el?.scrollIntoView?.({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
    el?.focus({ preventScroll: true })
    setCurrent(name)
  }

  return (
    <div ref={scroller} className="ad-enter h-full overflow-y-auto">
      <div className="mx-auto max-w-[1040px] px-6 pb-24 pt-6 lg:grid lg:pt-14 lg:grid-cols-[200px_minmax(0,1fr)] lg:gap-14">
        <aside className="lg:sticky lg:top-14 lg:self-start">
          <button
            onClick={() => openHelp(false)}
            className="-ml-2 flex h-8 items-center gap-1.5 rounded-md px-2 text-[0.8125rem] text-muted hover:bg-surface hover:text-fg"
          >
            <ArrowLeft size={15} aria-hidden />
            Back
          </button>
          {formats.length > 0 && (
            <nav aria-label="Formats" className="-mx-6 mt-4 overflow-x-auto px-6 [scrollbar-width:none] lg:mx-0 lg:mt-6 lg:overflow-visible lg:px-0">
              <ul className="flex gap-1 lg:flex-col lg:gap-0.5">
                {formats.map((f) => (
                  <li key={f.name}>
                    <button
                      onClick={() => go(f.name)}
                      aria-current={current === f.name ? 'true' : undefined}
                      className="ad-help-index flex h-8 w-full items-center gap-2 whitespace-nowrap rounded-md px-2 text-left text-[0.8125rem] text-muted hover:bg-surface hover:text-fg"
                    >
                      <FileIcon format={f.name} size={16} />
                      {f.title}
                    </button>
                  </li>
                ))}
              </ul>
            </nav>
          )}
        </aside>

        <main className="mt-8 min-w-0 lg:mt-0">
          {help.isError ? (
            <p className="text-danger">The help page couldn’t be loaded. Try again in a moment.</p>
          ) : !help.data ? (
            <p className="text-muted" aria-busy="true">
              Loading…
            </p>
          ) : (
            <>
              <h1 className="font-serif text-[2.125rem] leading-[2.625rem] tracking-[-0.015em] text-fg">{help.data.title}</h1>
              <p className="mt-4 max-w-[60ch] font-serif text-[1.0625rem] leading-7 text-muted">{help.data.intro}</p>
              {formats.length === 0 && <p className="mt-10 text-muted">Uploads are turned off on this server.</p>}
              <div className="mt-12">
                {formats.map((f) => (
                  <Entry key={f.name} f={f} />
                ))}
              </div>
              {help.data.notes.length > 0 && (
                <section className="mt-4 border-t border-line pt-8" aria-label="Good to know">
                  <h2 className="text-[0.875rem] font-medium text-fg">Good to know</h2>
                  <Points items={help.data.notes} />
                </section>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  )
}

function Entry({ f }: { f: FormatHelp }) {
  return (
    <article id={`help-${f.name}`} tabIndex={-1} className="scroll-mt-10 border-t border-line py-9 outline-none" aria-labelledby={`help-${f.name}-title`}>
      <header className="flex items-start gap-4">
        <FileIcon format={f.name} size={40} className="shrink-0" />
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h2 id={`help-${f.name}-title`} className="font-serif text-[1.5rem] leading-8 text-fg">
              {f.title}
            </h2>
            <span className="ad-help-cap">
              <FileUp size={14} aria-hidden />
              {f.limit}
            </span>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <ul className="contents" aria-label={`${f.title} file types`}>
              {f.extensions.map((x) => (
                <li key={x} className="ad-help-ext">
                  {x}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </header>
      <div className="mt-4 max-w-[64ch] sm:pl-12">
        {f.summary && <p className="font-serif text-[1.0625rem] leading-7 text-fg">{f.summary}</p>}
        {f.how.length > 0 && (
          <>
            <h3 className="mt-5 text-[0.8125rem] font-medium text-muted">How EveryDoc reads it</h3>
            <Points items={f.how} />
          </>
        )}
        {f.ask.length > 0 && (
          <>
            <h3 className="mt-5 text-[0.8125rem] font-medium text-muted">You could ask</h3>
            <ul className="mt-2 space-y-1.5">
              {f.ask.map((q) => (
                <li key={q} className="border-l-2 border-accent/60 pl-3 font-serif text-[0.9375rem] italic leading-6 text-fg/90">
                  {q}
                </li>
              ))}
            </ul>
          </>
        )}
        {f.notes.map((n) => (
          <p key={n} className="mt-4 text-[0.8125rem] leading-5 text-muted">
            {n}
          </p>
        ))}
      </div>
    </article>
  )
}

function Points({ items }: { items: string[] }) {
  return (
    <ul className="mt-2 space-y-1.5">
      {items.map((p) => (
        <li key={p} className="flex gap-2.5 text-[0.875rem] leading-6 text-fg">
          <span aria-hidden className="mt-[10px] size-1 shrink-0 rounded-full bg-accent" />
          <span>{p}</span>
        </li>
      ))}
    </ul>
  )
}
