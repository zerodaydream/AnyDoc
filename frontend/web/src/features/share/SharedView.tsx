import { useQuery } from '@tanstack/react-query'
import { FileSearch, Link2Off, Lock } from 'lucide-react'
import { useEffect, useMemo, useRef, useSyncExternalStore, type ReactNode } from 'react'
import { QuoteText } from '../chat/TeX'
import { FileIcon } from '../../components/FileIcon'
import { LogoMark, Wordmark } from '../../components/Logo'
import { Spinner } from '../../components/ui/Spinner'
import { api, whereLabel, type DocumentOut, type PublicShare, type SharedCitation, type SharedMessage } from '../../lib/api'
import { useUi } from '../../stores/ui'
import { numbered } from '../chat/answerReducer'
import { AnswerMarkdown } from '../chat/AnswerMarkdown'
import { fileNoun } from '../chat/askLabel'
import { UserTurn } from '../chat/MessageActions'
import { WebAnswer } from '../chat/WebAnswer'
import { DocumentViewer } from '../../viewers/core/DocumentViewer'
import { publicSource, ViewerSourceProvider } from '../../viewers/core/source'
import { ShareThemeToggle } from './ShareThemeToggle'
import { longDate } from './store'

const wideQuery = typeof window.matchMedia === 'function' ? window.matchMedia('(min-width: 900px)') : null // same break as the app
const useWide = () =>
  useSyncExternalStore(
    (cb) => {
      wideQuery?.addEventListener('change', cb)
      return () => wideQuery?.removeEventListener('change', cb)
    },
    () => wideQuery?.matches ?? true,
  )

/** The public, read-only page a share link opens, without sign-in. A sources link shows the conversation and its
 * cited passages; a document link (Pro) adds the document viewer beside it (download is in its toolbar). */
export function SharedView({ token }: { token: string }) {
  const share = useQuery({ queryKey: ['public-share', token], queryFn: () => api.publicShare(token), retry: false })
  const doc = share.data?.access === 'document' ? share.data.document : null

  useEffect(() => {
    if (share.data) document.title = `${share.data.title} · EveryDoc`
  }, [share.data])

  return (
    <div className={doc ? 'flex h-dvh flex-col bg-bg text-fg' : 'min-h-dvh bg-bg text-fg'}>
      <header className="sticky top-0 z-10 flex h-14 shrink-0 items-center justify-between gap-2 border-b border-line bg-bg/90 px-4 backdrop-blur">
        <a href="/" aria-label="EveryDoc home">
          <Wordmark height={26} />
        </a>
        <a href="/" target="_blank" rel="noopener" className="h-8 rounded-full bg-fg px-3.5 text-[0.8125rem] font-medium leading-8 text-bg hover:opacity-90">
          Try EveryDoc
        </a>
      </header>

      {share.isPending ? (
        <div className="grid h-[60dvh] place-items-center text-muted">
          <Spinner size={20} />
        </div>
      ) : share.isError ? (
        <div className="ad-enter mx-auto mt-24 max-w-md px-6 text-center">
          <Link2Off size={28} className="mx-auto text-muted" aria-hidden />
          <h1 className="mt-4 font-serif text-[1.5rem] leading-8">This link isn’t available</h1>
          <p className="mt-2 text-[0.875rem] leading-[1.375rem] text-muted">It may have expired, or its owner deleted it.</p>
        </div>
      ) : doc ? (
        <WithDocument token={token} doc={doc}>
          <Conversation share={share.data} />
        </WithDocument>
      ) : (
        <main className="ad-enter mx-auto w-full max-w-[70ch] px-4 pb-24 pt-8">
          <Conversation share={share.data} />
        </main>
      )}
      <ShareThemeToggle token={token} linkTheme={share.data?.theme} />
    </div>
  )
}

/** The conversation beside the document viewer (tabs on narrow screens, as in the app). */
function WithDocument({ token, doc, children }: { token: string; doc: DocumentOut; children: ReactNode }) {
  const wide = useWide()
  const { mobileTab, setMobileTab } = useUi()
  const source = useMemo(() => publicSource(token), [token])
  const chat = (
    <div className="h-full overflow-y-auto">
      <main className="ad-enter mx-auto w-full max-w-[70ch] px-4 pb-24 pt-8">{children}</main>
    </div>
  )
  const viewer = (
    <ViewerSourceProvider value={source}>
      <div className="ad-enter ad-enter-late h-full">
        <DocumentViewer key={doc.id} doc={doc} />
      </div>
    </ViewerSourceProvider>
  )
  if (wide) {
    return (
      <div className="grid min-h-0 flex-1 grid-cols-2">
        <div className="min-h-0">{chat}</div>
        <div className="min-h-0 border-l border-line">{viewer}</div>
      </div>
    )
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div role="tablist" className="flex shrink-0 border-b border-line">
        {(['chat', 'document'] as const).map((t) => (
          <button
            key={t}
            role="tab"
            aria-selected={mobileTab === t}
            onClick={() => setMobileTab(t)}
            className={`h-10 flex-1 capitalize ${mobileTab === t ? 'border-b-2 border-accent text-fg' : 'text-muted'}`}
          >
            {t === 'chat' ? 'Conversation' : 'Document'}
          </button>
        ))}
      </div>
      <div className="min-h-0 flex-1">{mobileTab === 'chat' ? chat : viewer}</div>
    </div>
  )
}

function Conversation({ share }: { share: PublicShare }) {
  const noun = fileNoun(share.document_format)
  const until = longDate(share.expires_at)
  return (
    <>
      <h1 className="font-serif text-[1.75rem] leading-9">{share.title}</h1>
      <p className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[0.8125rem] text-muted">
        <span className="flex min-w-0 items-center gap-1.5">
          <FileIcon format={share.document_format} size={18} />
          <FileName name={share.document_title} />
        </span>
        <span aria-hidden className="hidden sm:inline">
          ·
        </span>
        <span className="basis-full sm:basis-auto">Shared {longDate(share.created_at)}</span>
      </p>
      <p className="mt-4 flex gap-2 rounded-lg border border-line bg-surface/60 px-3 py-2 text-[0.8125rem] leading-5 text-muted">
        <Lock size={14} className="mt-[3px] shrink-0" aria-hidden />
        <span>
          {share.access === 'document'
            ? `A read-only copy, shared with its ${noun}. Select a source to see it in the ${noun}. The link works until ${until}.`
            : `A read-only copy. The ${noun} itself isn’t shared; each source shows only the passage it cites. The link works until ${until}.`}
        </span>
      </p>
      <div className="mt-8 flex flex-col gap-8">
        {share.messages.map((m) => (m.role === 'user' ? <UserTurn key={m.id} text={m.content} style={m.rewrite?.style} /> : <SharedAnswer key={m.id} m={m} noun={noun} />))}
      </div>
    </>
  )
}

/** A file name that shortens its stem, never its extension: "Q3 Financial Repo….pdf". */
function FileName({ name }: { name: string }) {
  const dot = name.lastIndexOf('.')
  const [stem, ext] = dot > 0 && dot >= name.length - 6 ? [name.slice(0, dot), name.slice(dot)] : [name, '']
  return (
    <span className="flex min-w-0" title={name}>
      <span className="truncate">{stem}</span>
      {ext && <span className="shrink-0">{ext}</span>}
    </span>
  )
}

function SharedAnswer({ m, noun }: { m: Extract<SharedMessage, { role: 'assistant' }>; noun: string }) {
  const segs = numbered(m.segments)
  const sources = segs.flatMap((s) => s.numbered)
  const hasText = m.segments.length > 0
  return (
    <div className="flex gap-3.5">
      <LogoMark size={32} className="-mt-0.5" />
      <article className="min-w-0 flex-1 font-serif text-[0.9375rem] leading-[1.8125rem]">
        {hasText ? (
          <AnswerMarkdown id={m.id} segs={segs} partial={false} animate={false} stillBefore={Number.MAX_SAFE_INTEGER} />
        ) : (
          <p>{m.status === 'insufficient_evidence' ? `I couldn’t find an answer to this in the ${noun}.` : 'No answer was given.'}</p>
        )}
        {sources.length > 0 && (
          <section className="mt-4 font-sans" aria-label={`Sources found in the ${noun}`}>
            <h3 className="mb-2 flex items-center gap-1.5 text-[0.7812rem] font-medium text-muted">
              <FileSearch size={14} aria-hidden />
              Sources found in the {noun}
              <span className="text-muted/70">· {sources.length}</span>
            </h3>
            {sources.map(({ n, c }) => (
              <Source key={n} id={m.id} n={n} c={c as SharedCitation} />
            ))}
          </section>
        )}
        <WebAnswer web={m.web} />
      </article>
    </div>
  )
}

/** A passage whose quote was cut inside a word or command ("\\" | "mathcal … p^" | "h), …", from older answers):
 * the cut pieces move into the quote, so each formula is typeset whole. */
function wholeWords(p: { before: string; quote: string; after: string }) {
  const head = /(?:\\?[\p{L}]*)$/u.exec(p.before)![0]
  const tail = /^\p{L}+/u.exec(p.after)?.[0] ?? ''
  const cutStart = head && /^\p{L}/u.test(p.quote)
  const cutEnd = tail && (/[\p{L}^_\\]$/u.test(p.quote))
  return {
    before: cutStart ? p.before.slice(0, -head.length) : p.before,
    quote: (cutStart ? head : '') + p.quote + (cutEnd ? tail : ''),
    after: cutEnd ? p.after.slice(tail.length) : p.after,
  }
}

/** A cited source, always open: its number, where it is, and the passage around the quote with the quote marked.
 * Selecting it or its [n] rings it; on a document link the viewer also jumps to it. */
function Source({ id, n, c }: { id: string; n: number; c: SharedCitation }) {
  const active = useUi((s) => s.active?.key === `${id}:${n}`)
  const seq = useUi((s) => (s.active?.key === `${id}:${n}` ? s.active.seq : 0))
  const activate = useUi((s) => s.activate)
  const card = useRef<HTMLButtonElement>(null)
  const passage = c.passage && wholeWords(c.passage)
  useEffect(() => {
    if (active) card.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  }, [active, seq])
  return (
    <button
      ref={card}
      type="button"
      onClick={() => activate(`${id}:${n}`, n, c)}
      aria-label={`Source ${n}, ${whereLabel(c)}`}
      className={`mb-2 flex w-full gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors duration-300 ${
        active ? 'border-accent/60 bg-surface' : 'border-line bg-surface/40 hover:bg-surface/70'
      }`}
    >
      <span
        className={`mt-[3px] inline-flex h-[18px] min-w-[18px] shrink-0 items-center justify-center rounded-[5px] text-[0.6875rem] font-semibold tabular-nums transition-colors ${
          active ? 'bg-accent text-on-accent' : 'bg-accent/15 text-accent'
        }`}
      >
        {n}
      </span>
      <div className="min-w-0 flex-1">
        <p className="mb-1 text-[0.75rem] font-medium text-muted">{whereLabel(c, true)}</p>
        <p className={`font-serif text-[0.9062rem] leading-[1.5625rem] text-fg/85 ${passage ? '' : 'italic'}`}>
          {/* The passage around the quote is raw block text too, so its LaTeX is typeset like the quote's. */}
          {passage?.before && <QuoteText quote={passage.before} />}
          <mark className="rounded-[3px] bg-[var(--evidence)] px-0.5 text-fg"><QuoteText quote={passage?.quote ?? c.quote} /></mark>
          {passage?.after && <QuoteText quote={passage.after} />}
        </p>
      </div>
    </button>
  )
}
