import { useQuery } from '@tanstack/react-query'
import { Menu, PanelLeftOpen, PanelRightClose, PanelRightOpen } from 'lucide-react'
import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { Group, Panel, Separator, useDefaultLayout, usePanelRef } from 'react-resizable-panels'
import { ChatPanel } from '../features/chat/ChatPanel'
import { HelpPage } from '../features/help/HelpPage'
import { ProfilePage } from '../features/profile/ProfilePage'
import { Home } from '../features/home/Home'
import { Sidebar } from '../features/sessions/Sidebar'
import { FileIcon } from '../components/FileIcon'
import { Wordmark } from '../components/Logo'
import { BlockedFileDialog, REFUSED } from '../features/workspace/BlockedFileDialog'
import { ProcessingState } from '../features/workspace/ProcessingState'
import { api, TERMINAL, type SessionOut } from '../lib/api'
import { useUi } from '../stores/ui'
import { DocumentViewer } from '../viewers/core/DocumentViewer'
import { SidebarResizer } from './SidebarResizer'
import { useSidebarWidth } from './sidebarWidth'

const wideQuery = window.matchMedia('(min-width: 900px)')
const useWide = () =>
  useSyncExternalStore(
    (cb) => {
      wideQuery.addEventListener('change', cb)
      return () => wideQuery.removeEventListener('change', cb)
    },
    () => wideQuery.matches,
  )
const iconBtn = 'grid size-8 place-items-center rounded-md text-muted hover:bg-surface hover:text-fg'

export function App() {
  const wide = useWide()
  const { sessionId, help, profile, sidebarOpen, toggleSidebar, openSession } = useUi()
  const [drawer, setDrawer] = useState(false)
  const menuBtn = useRef<HTMLButtonElement>(null)
  // Focus leaves the drawer before it turns inert, so no hidden element keeps focus.
  const closeDrawer = () => {
    menuBtn.current?.focus()
    setDrawer(false)
  }
  const [sidebarWidth, setSidebarWidth] = useSidebarWidth()
  const [resizing, setResizing] = useState(false)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') {
        e.preventDefault()
        if (wide) toggleSidebar()
        else setDrawer((d) => !d)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [wide, toggleSidebar])

  const main = help ? <HelpPage /> : profile ? <ProfilePage /> : sessionId ? <SessionView key={sessionId} sessionId={sessionId} wide={wide} /> : <Home />

  if (!wide) {
    return (
      <div className="flex h-full flex-col">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-2">
          <button ref={menuBtn} className={iconBtn} onClick={() => setDrawer(true)} aria-label="Show conversations">
            <Menu size={18} />
          </button>
          <button type="button" onClick={() => openSession(null)} aria-label="EveryDoc AI: new conversation" className="rounded-lg px-1 py-0.5">
            <Wordmark height={26} />
          </button>
        </header>
        <main className="min-h-0 flex-1">{main}</main>
        {/* Always mounted so it can slide both ways; inert and see-through while closed. */}
        <div
          className={`fixed inset-0 z-40 ${drawer ? '' : 'pointer-events-none'}`}
          role="dialog"
          aria-modal="true"
          aria-label="Conversations"
          inert={!drawer} // inert also hides it from assistive tech; aria-hidden on a focused subtree is refused
        >
          <button
            tabIndex={-1}
            className={`absolute inset-0 bg-black/50 transition-opacity duration-300 ease-out motion-reduce:transition-none ${drawer ? 'opacity-100' : 'opacity-0'}`}
            onClick={closeDrawer}
            aria-label="Close conversations"
          />
          <div
            className={`absolute inset-y-0 left-0 w-[84vw] max-w-[300px] border-r border-line shadow-2xl transition-transform duration-300 ease-[cubic-bezier(0.32,0.72,0,1)] motion-reduce:transition-none ${drawer ? 'translate-x-0' : '-translate-x-full'}`}
          >
            <Sidebar onNavigate={closeDrawer} onClose={closeDrawer} />
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="flex h-full">
      <aside
        className={`shrink-0 overflow-hidden ${resizing ? '' : 'transition-[width] duration-300 ease-[cubic-bezier(0.32,0.72,0,1)] motion-reduce:transition-none'}`}
        style={{ width: sidebarOpen ? sidebarWidth : 0 }}
        inert={!sidebarOpen}
      >
        <div
          className={`h-full transition-opacity duration-300 ease-out motion-reduce:transition-none ${sidebarOpen ? 'opacity-100' : 'opacity-0'}`}
          style={{ width: sidebarWidth }}
        >
          <Sidebar />
        </div>
      </aside>
      {sidebarOpen && <SidebarResizer width={sidebarWidth} onResize={setSidebarWidth} onDragging={setResizing} />}
      <main className="relative min-w-0 flex-1">
        {!sidebarOpen && (
          <button
            className={`${iconBtn} absolute left-2 top-3 z-10 bg-bg`}
            onClick={() => toggleSidebar(true)}
            aria-label="Show sidebar"
            title="Show sidebar (Ctrl+B)"
          >
            <PanelLeftOpen size={17} />
          </button>
        )}
        {main}
      </main>
    </div>
  )
}

function SessionView({ sessionId, wide }: { sessionId: string; wide: boolean }) {
  const { openSession, mobileTab, setMobileTab, sidebarOpen } = useUi()
  const sessions = useQuery({ queryKey: ['sessions'], queryFn: api.sessions })
  const session = sessions.data?.find((s) => s.id === sessionId)
  const doc = useQuery({
    queryKey: ['document', session?.document_id],
    queryFn: () => api.getDocument(session!.document_id),
    enabled: !!session,
    refetchInterval: (q) => (q.state.data && TERMINAL.includes(q.state.data.status) ? false : 1000),
  })

  useEffect(() => {
    if (sessions.isSuccess && !session) openSession(null, { force: true }) // deleted or foreign link
  }, [sessions.isSuccess, session, openSession])

  if (!session || !doc.data) return null
  const refused = doc.data.error && REFUSED.has(doc.data.error.code) ? doc.data.error : null
  if (refused) return <BlockedFileDialog sessionId={session.id} message={refused.message} />
  // Both panes enter softly on open: the conversation first, the document a beat later (.ad-enter in index.css).
  const chat = (
    <div className="ad-enter flex h-full flex-col">
      {wide && <ChatHeader session={session} indent={!sidebarOpen} />}
      <div className="min-h-0 flex-1">
        {doc.data.status === 'ready' ? <ChatPanel key={session.id} session={session} doc={doc.data} /> : <ProcessingState doc={doc.data} />}
      </div>
    </div>
  )
  const viewer = (
    <div className="ad-enter ad-enter-late h-full">
      <DocumentViewer key={doc.data.id} doc={doc.data} ask />
    </div>
  )

  if (!wide) {
    return (
      <div className="flex h-full flex-col">
        <div role="tablist" className="flex shrink-0 border-b border-line">
          {(['chat', 'document'] as const).map((t) => (
            <button
              key={t}
              role="tab"
              aria-selected={mobileTab === t}
              onClick={() => setMobileTab(t)}
              className={`h-10 flex-1 ${mobileTab === t ? 'border-b-2 border-accent text-fg' : 'text-muted'}`}
            >
              {t === 'chat' ? 'Conversation' : 'Document'}
            </button>
          ))}
        </div>
        {/* Both stay mounted so the PDF keeps its place when switching tabs. */}
        <div className={`min-h-0 flex-1 ${mobileTab === 'chat' ? '' : 'hidden'}`}>{chat}</div>
        <div className={`min-h-0 flex-1 ${mobileTab === 'document' ? '' : 'hidden'}`}>{viewer}</div>
      </div>
    )
  }
  return <SplitView chat={chat} viewer={viewer} />
}

function ChatHeader({ session, indent }: { session: SessionOut; indent: boolean }) {
  return (
    <div className={`flex h-14 shrink-0 items-center gap-2.5 border-b border-line pr-4 ${indent ? 'pl-12' : 'pl-5'}`}>
      <FileIcon format={session.document_format} size={22} label={session.document_title} />
      <div className="min-w-0">
        <h1 className="truncate text-[0.875rem] font-medium leading-5 text-fg">{session.title ?? 'New conversation'}</h1>
        <p className="truncate text-[0.75rem] leading-4 text-muted">{session.document_title}</p>
      </div>
    </div>
  )
}

function SplitView({ chat, viewer }: { chat: ReactNode; viewer: ReactNode }) {
  const layout = useDefaultLayout({ id: 'everydoc.workspace', storage: safeStorage })
  const viewerPanel = usePanelRef()
  const [collapsed, setCollapsed] = useState(false)
  const [gliding, setGliding] = useState(false) // only a toggle animates: dragging the divider follows the pointer
  const glideEnd = useRef<number | undefined>(undefined)
  const toggle = () => {
    const p = viewerPanel.current
    if (!p) return
    setGliding(true)
    window.clearTimeout(glideEnd.current)
    glideEnd.current = window.setTimeout(() => setGliding(false), 320)
    if (p.isCollapsed()) p.expand()
    else p.collapse()
  }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === '\\') {
        e.preventDefault()
        toggle()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  return (
    <Group orientation="horizontal" defaultLayout={layout.defaultLayout} onLayoutChanged={layout.onLayoutChanged} className={`h-full ${gliding ? 'ad-split-glide' : ''}`}>
      <Panel id="chat" defaultSize="42" minSize={360}>
        {chat}
      </Panel>
      <Separator className="group relative w-px bg-line outline-none focus-visible:bg-accent data-[separator=active]:bg-accent data-[separator=hover]:bg-accent/60">
        <span className="absolute inset-y-0 -left-1.5 -right-1.5" aria-hidden />
        <button
          onClick={toggle}
          // Collapsed, the separator is the window's right edge: the button sits just inside it, always shown.
          className={`absolute top-3.5 z-10 grid size-7 place-items-center rounded-md border border-line bg-bg text-muted hover:text-fg ${
            collapsed ? 'right-3' : 'left-1/2 -translate-x-1/2 opacity-0 focus-visible:opacity-100 group-hover:opacity-100'
          }`}
          aria-label={collapsed ? 'Show document (Ctrl+\\)' : 'Hide document (Ctrl+\\)'}
        >
          {collapsed ? <PanelRightOpen size={14} /> : <PanelRightClose size={14} />}
        </button>
      </Separator>
      <Panel
        id="viewer"
        defaultSize="58"
        minSize={360}
        collapsible
        collapsedSize={0}
        panelRef={viewerPanel}
        onResize={() => setCollapsed(viewerPanel.current?.isCollapsed() ?? false)}
      >
        <div className={`h-full transition-opacity duration-300 ease-out motion-reduce:transition-none ${collapsed ? 'opacity-0' : 'opacity-100'}`}>
          {viewer}
        </div>
      </Panel>
    </Group>
  )
}

const safeStorage = {
  getItem: (k: string) => {
    try {
      return localStorage.getItem(k)
    } catch {
      return null
    }
  },
  setItem: (k: string, v: string) => {
    try {
      localStorage.setItem(k, v)
    } catch {
      /* layout persistence is a convenience */
    }
  },
}
