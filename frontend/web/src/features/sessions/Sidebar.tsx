import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CircleHelp, Ellipsis, FileText, Link2, LogOut, Moon, PanelLeftClose, Pencil, Plus, Quote, ScrollText, Share, Sun, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { FileIcon } from '../../components/FileIcon'
import { PopMenu } from '../../components/ui/PopMenu'
import { Tooltip } from '../../components/ui/Tooltip'
import { api, type SessionOut } from '../../lib/api'
import { useAccount } from '../../stores/account'
import { useUi } from '../../stores/ui'
import { bucket } from './bucket'
import { Wordmark } from '../../components/Logo'
import { DeleteNotice } from '../legal/DeleteNotice'
import { deleteNoticeSeen, markDeleteNoticeSeen } from '../legal/notice'
import { TermsDialog } from '../legal/TermsDialog'
import { usePlan } from '../plans/plan'
import { UsageMeter } from '../plans/UsageMeter'
import { Avatar } from '../../components/Avatar'
import { useSharedLinks } from '../share/store'
import { useShareThread } from '../share/useShareThread'
import { canShareDocument } from '../share/canShare'
import { ShareDocumentConfirm } from '../share/ShareDocumentConfirm'

/** `onClose` hides the phone drawer; without it the button collapses the desktop sidebar. */
export function Sidebar({ onNavigate, onClose }: { onNavigate?: () => void; onClose?: () => void }) {
  const sessions = useQuery({ queryKey: ['sessions'], queryFn: api.sessions })
  const { sessionId, openSession, toggleSidebar, theme, toggleTheme, help, openHelp } = useUi()
  const showLinks = useSharedLinks((s) => s.show)
  const [terms, setTerms] = useState(false)

  const groups: [string, SessionOut[]][] = []
  // A conversation is listed once it has a first question (its title), or while it is open.
  for (const s of (sessions.data ?? []).filter((x) => x.title || x.id === sessionId)) {
    const b = bucket(s.updated_at)
    const g = groups.find(([name]) => name === b)
    if (g) g[1].push(s)
    else groups.push([b, [s]])
  }

  return (
    <nav aria-label="Conversations" className="flex h-full w-full flex-col bg-sunken">
      <div className="flex h-14 shrink-0 items-center justify-between pl-4 pr-2">
        <button
          type="button"
          onClick={() => {
            openSession(null)
            onNavigate?.()
          }}
          aria-label="EveryDoc AI: new conversation"
          title="New conversation"
          className="-ml-1 rounded-lg px-1 py-0.5 hover:bg-surface/60"
        >
          <Wordmark height={32} halo="var(--sunken)" />
        </button>
        <button
          onClick={() => (onClose ? onClose() : toggleSidebar(false))}
          className="grid size-10 touch-manipulation place-items-center rounded-md text-muted hover:bg-surface hover:text-fg md:size-8"
          aria-label="Hide sidebar"
          title="Hide sidebar (Ctrl+B)"
        >
          <PanelLeftClose size={17} />
        </button>
      </div>
      <div className="px-2 pb-2">
        <button
          onClick={() => {
            openSession(null)
            onNavigate?.()
          }}
          className="flex h-9 w-full items-center gap-2 rounded-lg px-2.5 text-fg hover:bg-surface"
        >
          <span className="grid size-5 place-items-center rounded-full bg-accent text-on-accent">
            <Plus size={13} strokeWidth={2.5} />
          </span>
          New conversation
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        {sessions.isSuccess && sessions.data.length === 0 && (
          <p className="px-2.5 pt-2 text-[0.8125rem] leading-5 text-muted">Your conversations will appear here.</p>
        )}
        {groups.map(([name, items]) => (
          <section key={name} className="mt-3 first:mt-1">
            <h2 className="px-2.5 pb-1 text-[0.75rem] font-medium text-muted">{name}</h2>
            <ul>
              {items.map((s) => (
                <SessionRow
                  key={s.id}
                  s={s}
                  active={s.id === sessionId}
                  onOpen={() => {
                    openSession(s.id)
                    onNavigate?.()
                  }}
                />
              ))}
            </ul>
          </section>
        ))}
      </div>
      <Account onNavigate={onNavigate} />
      <div className="flex items-center gap-1 border-t border-line px-2 py-2">
        <button
          onClick={toggleTheme}
          className="flex h-8 items-center gap-2 rounded-md px-2 text-[0.8125rem] text-muted hover:bg-surface hover:text-fg"
        >
          {theme === 'dark' ? <Sun size={15} aria-label="Light theme" /> : <Moon size={15} aria-label="Dark theme" />}
        </button>
        <button
          onClick={() => {
            openHelp(true)
            onNavigate?.()
          }}
          title="Help: what EveryDoc reads, and how"
          aria-label="Help"
          aria-current={help ? 'page' : undefined}
          className={`ml-auto grid size-8 place-items-center rounded-md hover:bg-surface hover:text-fg ${help ? 'bg-surface text-fg' : 'text-muted'}`}
        >
          <CircleHelp size={15} aria-hidden />
        </button>
        <Tooltip content="Shared links" side="right">
          <button
            onClick={showLinks}
            aria-label="Shared links"
            className="grid size-8 place-items-center rounded-md text-muted hover:bg-surface hover:text-fg"
          >
            <Link2 size={15} aria-hidden />
          </button>
        </Tooltip>
        <button
          onClick={() => setTerms(true)}
          title="Terms and conditions"
          aria-label="Terms and conditions"
          className="flex h-8 items-center gap-1.5 whitespace-nowrap rounded-md px-2 text-[0.75rem] text-muted hover:bg-surface hover:text-fg"
        >
          <ScrollText size={14} aria-hidden />
          Terms
        </button>
      </div>
      {terms && <TermsDialog onClose={() => setTerms(false)} />}
    </nav>
  )
}

function SessionRow({ s, active, onOpen }: { s: SessionOut; active: boolean; onOpen: () => void }) {
  const qc = useQueryClient()
  const openSession = useUi((st) => st.openSession)
  const [editing, setEditing] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [notice, setNotice] = useState(false) // first delete in this browser: explain, point to the terms
  const [terms, setTerms] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const thread = useShareThread(s.id)
  const pro = canShareDocument(usePlan())
  const [confirmDoc, setConfirmDoc] = useState(false) // "Share with document…" asks once
  const rename = useMutation({
    mutationFn: (title: string) => api.renameSession(s.id, title),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['sessions'] }),
  })
  const remove = useMutation({
    mutationFn: () => api.deleteSession(s.id),
    onSuccess: (r) => {
      if (active) openSession(null, { force: true }) // it's gone: nothing to stay on
      void qc.invalidateQueries({ queryKey: ['sessions'] })
      if (r.document_deleted) void qc.invalidateQueries({ queryKey: ['documents'] })
    },
  })

  useEffect(() => {
    if (editing) input.current?.select()
  }, [editing])
  useEffect(() => {
    if (!confirming) return
    const t = setTimeout(() => setConfirming(false), 3000)
    return () => clearTimeout(t)
  }, [confirming])

  const title = s.title ?? 'New conversation'

  if (editing) {
    return (
      <li>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            const v = input.current?.value.trim()
            if (v && v !== s.title) rename.mutate(v)
            setEditing(false)
          }}
        >
          <input
            ref={input}
            defaultValue={title}
            maxLength={200}
            onBlur={(e) => e.currentTarget.form?.requestSubmit()}
            onKeyDown={(e) => e.key === 'Escape' && setEditing(false)}
            aria-label="Conversation name"
            className="h-[52px] w-full rounded-lg border border-accent bg-bg px-2.5 text-fg outline-none"
          />
        </form>
      </li>
    )
  }

  return (
    <li className="group relative">
      {/* Every conversation shows its full title and document on hover (not only cut-off titles: a short title
          can still sit over a cut-off document name, and readers expect the same popup on every row). */}
      <Tooltip
        side="right"
        content={
          <span className="flex flex-col gap-1.5">
            <span>{title}</span>
            <span className="flex items-center gap-2 text-[0.7812rem] text-muted">
              <FileIcon format={s.document_format} size={16} />
              <span className="min-w-0 break-words">{s.document_filename}</span>
            </span>
          </span>
        }
      >
        <button
          onClick={onOpen}
          onDoubleClick={() => setEditing(true)}
          aria-current={active ? 'page' : undefined}
          className={`flex w-full items-center gap-2.5 rounded-lg py-1.5 pl-2 pr-10 text-left ${
            active ? 'bg-surface text-fg' : 'text-fg/85 hover:bg-surface/60'
          }`}
        >
          <FileIcon format={s.document_format} size={26} className={active ? '' : 'opacity-90'} />
          <span className="flex min-w-0 flex-col">
            <span className="truncate">{title}</span>
            <span className="truncate text-[0.75rem] leading-4 text-muted">{s.document_title}</span>
          </span>
        </button>
      </Tooltip>
      <div
        className={`absolute right-1.5 top-1/2 flex -translate-y-1/2 items-center gap-0.5 ${
          confirming || thread.busy || confirmDoc ? '' : 'opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 has-[[aria-expanded=true]]:opacity-100'
        }`}
      >
        {confirming ? (
          <button
            onClick={() => remove.mutate()}
            className="h-7 rounded-md bg-danger px-2 text-[0.75rem] font-medium text-white"
            aria-label={`Confirm delete ${title}`}
          >
            Delete
          </button>
        ) : (
          <PopMenu
            label={`Options for ${title}`}
            trigger={<Ellipsis size={15} aria-hidden />}
            className="grid size-7 place-items-center rounded-md text-muted hover:bg-line hover:text-fg aria-expanded:bg-line aria-expanded:text-fg"
            items={[
              pro
                ? {
                    label: 'Share',
                    icon: <Share size={14} />,
                    children: [
                      { label: 'Sources only', icon: <Quote size={14} />, onSelect: () => void thread.share('sources'), busy: thread.busy === 'sources', keepOpen: true },
                      { label: 'With document', icon: <FileText size={14} />, onSelect: () => setConfirmDoc(true) },
                    ],
                  }
                : { label: 'Share', icon: <Share size={14} />, onSelect: () => void thread.share('sources'), busy: thread.busy === 'sources', keepOpen: true },
              { label: 'Rename', icon: <Pencil size={14} />, onSelect: () => setEditing(true) },
              {
                label: 'Delete',
                icon: <Trash2 size={14} />,
                danger: true,
                onSelect: () => (deleteNoticeSeen() ? setConfirming(true) : setNotice(true)),
              },
            ]}
          />
        )}
      </div>
      {remove.error && (
        <p role="alert" className="px-2.5 pb-1 text-[0.75rem] leading-4 text-danger">
          {remove.error.message}
        </p>
      )}
      {notice && (
        <DeleteNotice
          title={title}
          onCancel={() => setNotice(false)}
          onReadTerms={() => setTerms(true)}
          onConfirm={() => {
            markDeleteNoticeSeen()
            setNotice(false)
            remove.mutate()
          }}
        />
      )}
      {terms && <TermsDialog layer={1} onClose={() => setTerms(false)} />}
      {confirmDoc && (
        <ShareDocumentConfirm
          title={title}
          busy={thread.busy === 'document'}
          onCancel={() => setConfirmDoc(false)}
          onConfirm={() => void thread.share('document').finally(() => setConfirmDoc(false))}
        />
      )}
    </li>
  )
}

/** Who is signed in: picture, name and usage open the profile page; the icon signs out. Hidden in local mode. */
function Account({ onNavigate }: { onNavigate?: () => void }) {
  const { me, signOut } = useAccount()
  const plan = usePlan()
  const openProfile = useUi((s) => s.openProfile)
  if (!me || !signOut) return null
  const name = me.username ?? me.email ?? 'Account'
  return (
    <div className="flex items-center gap-1 border-t border-line px-2 py-2">
      {/* The profile button overlays the whole row; the plan meter is its own button stacked above it, never inside
          it (a button inside a button is invalid HTML and a meter click would open the profile too). */}
      <div className="relative flex min-w-0 flex-1 items-center gap-2 rounded-lg px-1 py-1 has-[>button:hover]:bg-surface">
        <button
          type="button"
          onClick={() => {
            openProfile(true)
            onNavigate?.()
          }}
          aria-label="Open profile"
          className="absolute inset-0 rounded-lg"
        />
        <Avatar size={28} />
        <div className="min-w-0 flex-1">
          <div className="truncate text-[0.8125rem] text-fg">{name}</div>
          {me.username && me.email && <div className="truncate text-[0.75rem] text-muted">{me.email}</div>}
          {plan && (
            <div className="relative">
              <UsageMeter plan={plan} />
            </div>
          )}
        </div>
      </div>
      <Tooltip content="Sign out" side="right">
        <button
          onClick={() => void signOut()}
          aria-label="Sign out"
          className="grid size-8 place-items-center rounded-md text-muted hover:bg-surface hover:text-fg"
        >
          <LogOut size={15} aria-hidden />
        </button>
      </Tooltip>
    </div>
  )
}
