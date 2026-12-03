import { useQueryClient } from '@tanstack/react-query'
import { Check, FileText, Globe, Link2, Quote } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { Dialog } from '../../components/ui/Dialog'
import { Spinner } from '../../components/ui/Spinner'
import { api, shareUrl, type Segment, type ShareAccess, type ShareOut } from '../../lib/api'
import { copyWhenReady } from '../../lib/clipboard'
import { numbered } from '../chat/answerReducer'
import { AnswerMarkdown } from '../chat/AnswerMarkdown'
import { usePlan } from '../plans/plan'
import { canShareDocument, linkDays } from './canShare'
import { longDate } from './store'

type State =
  | { kind: 'idle' }
  | { kind: 'busy' }
  | { kind: 'copied'; link: ShareOut }
  | { kind: 'ready'; link: ShareOut }
  | { kind: 'failed'; message: string; link?: ShareOut }

const NOT_COPIED = 'Couldn’t copy. Select the link below and copy it.'

/** Shares one answer (and its question) as a public link: a preview, then Create link, which copies it. Pro accounts
 * choose between sources only and the whole document. */
export function ShareDialog({
  sessionId,
  messageId,
  title,
  question,
  segments,
  onClose,
}: {
  sessionId: string
  messageId: string
  title: string
  question: string
  segments: Segment[]
  onClose: () => void
}) {
  const qc = useQueryClient()
  const pro = canShareDocument(usePlan())
  const [access, setAccess] = useState<ShareAccess>('sources')
  const [links, setLinks] = useState<Partial<Record<ShareAccess, ShareOut>>>({}) // one link per choice
  const [state, setState] = useState<State>({ kind: 'idle' })
  const link = links[access]

  useEffect(() => {
    if (state.kind !== 'copied') return
    const t = setTimeout(() => setState({ kind: 'ready', link: state.link }), 2200)
    return () => clearTimeout(t)
  }, [state])

  const choose = (a: ShareAccess) => {
    setAccess(a)
    setState(links[a] ? { kind: 'ready', link: links[a] } : { kind: 'idle' })
  }

  const create = () => {
    if (state.kind === 'busy') return
    if (link) {
      void navigator.clipboard?.writeText(shareUrl(link)).then(
        () => setState({ kind: 'copied', link }),
        () => setState({ kind: 'failed', message: NOT_COPIED, link }),
      )
      return
    }
    setState({ kind: 'busy' })
    const made = api.createShare(sessionId, messageId, access)
    const keep = (l: ShareOut) => {
      setLinks((all) => ({ ...all, [access]: l }))
      void qc.invalidateQueries({ queryKey: ['shares'] })
    }
    void copyWhenReady(made.then((l) => shareUrl(l)))
      .then(async () => {
        const l = await made
        keep(l)
        setState({ kind: 'copied', link: l })
      })
      .catch(async () => {
        const l = await made.catch(() => undefined)
        if (l) keep(l)
        setState(l ? { kind: 'failed', message: NOT_COPIED, link: l } : { kind: 'failed', message: 'Couldn’t create the link. Try again.' })
      })
  }

  const whole = access === 'document'
  return (
    <Dialog title={title} onClose={onClose} wide>
      <div className="relative max-h-[260px] overflow-hidden rounded-xl border border-line bg-sunken px-5 py-4" inert>
        <p className="mb-3 ml-auto w-fit max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-surface px-4 py-2 font-sans text-[0.875rem] leading-6 text-fg">{question}</p>
        <div className="font-serif text-[0.9375rem] leading-[1.6875rem] text-fg">
          <AnswerMarkdown id="share-preview" segs={numbered(segments)} partial={false} animate={false} stillBefore={Number.MAX_SAFE_INTEGER} />
        </div>
        <div aria-hidden className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-sunken to-transparent" />
      </div>

      {pro && (
        <div role="radiogroup" aria-label="What the link shares" className="mt-4 grid gap-2 sm:grid-cols-2">
          <Choice selected={!whole} onSelect={() => choose('sources')} icon={<Quote size={15} aria-hidden />} title="Sources only">
            The answer and the passages it cites. The file stays private.
          </Choice>
          <Choice selected={whole} onSelect={() => choose('document')} icon={<FileText size={15} aria-hidden />} title="With the document">
            Also the whole file, to read and download.
          </Choice>
        </div>
      )}
      {whole && (
        <p role="note" className="ad-pop-item mt-2 rounded-lg border border-line bg-surface/60 px-3 py-2 text-[0.8125rem] leading-5 text-fg/90">
          <span className="font-medium text-fg">Note: </span>
          <span>Anyone with this link can view and download the whole file for {linkDays('document')} days. You can delete the link any time in Shared links.</span>
        </p>
      )}

      <div className="mt-4 flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-2 text-[0.875rem] font-medium text-fg">
            <Globe size={15} aria-hidden />
            Share a public link to this message
          </p>
          <p className="mt-0.5 text-[0.8125rem] leading-5 text-muted">
            Anyone with the link can view it {link ? `until ${longDate(link.expires_at)}` : `for ${linkDays(access)} days`}.
            {!whole && ' The document stays private: only the cited passages are shown.'}
          </p>
        </div>
        <button
          type="button"
          onClick={create}
          disabled={state.kind === 'busy'}
          data-autofocus
          className="flex h-9 shrink-0 items-center gap-2 rounded-full bg-fg px-4 text-[0.8438rem] font-medium text-bg transition-[opacity,transform] hover:opacity-90 active:scale-[0.97] disabled:cursor-wait"
        >
          {state.kind === 'copied' ? (
            <>
              <Check size={15} aria-hidden className="ad-pop-item" />
              Copied
            </>
          ) : (
            <>
              <Link2 size={15} aria-hidden />
              {link ? 'Copy link' : whole ? 'Create link with document' : 'Create link'}
              {state.kind === 'busy' && <Spinner size={14} />}
            </>
          )}
        </button>
      </div>
      <p role="status" className="sr-only">
        {state.kind === 'busy' ? 'Creating link' : state.kind === 'copied' ? 'Link copied' : ''}
      </p>
      {state.kind === 'failed' && (
        <div className="mt-3">
          <p role="alert" className="text-[0.8125rem] text-danger">
            {state.message}
          </p>
          {state.link && (
            <input
              readOnly
              value={shareUrl(state.link)}
              onFocus={(e) => e.currentTarget.select()}
              aria-label="Share link"
              className="mt-1.5 h-9 w-full rounded-lg border border-line bg-surface px-3 font-mono text-[0.7812rem] text-fg outline-none"
            />
          )}
        </div>
      )}
    </Dialog>
  )
}

function Choice({ selected, onSelect, icon, title, children }: { selected: boolean; onSelect: () => void; icon: ReactNode; title: string; children: ReactNode }) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      onClick={onSelect}
      className={`flex gap-2.5 rounded-xl border px-3 py-2.5 text-left transition-[border-color,background-color] duration-150 ${
        selected ? 'border-accent/70 bg-accent/8' : 'border-line hover:border-muted/50'
      }`}
    >
      <span className={`mt-[2px] shrink-0 ${selected ? 'text-accent' : 'text-muted'}`}>{icon}</span>
      <span className="min-w-0">
        <span className="block text-[0.8438rem] font-medium leading-5 text-fg">{title}</span>
        <span className="block text-[0.7812rem] leading-[1.125rem] text-muted">{children}</span>
      </span>
    </button>
  )
}
