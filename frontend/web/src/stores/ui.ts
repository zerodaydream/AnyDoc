import { create } from 'zustand'
import { useAnswering } from './answering'
import type { Citation } from '../lib/api'

export type ActiveCitation = { key: string; n: number; citation: Citation; seq: number }
type Theme = 'dark' | 'light'

const read = (k: string) => {
  try {
    return localStorage.getItem(k)
  } catch {
    return null
  }
}
const write = (k: string, v: string) => {
  try {
    localStorage.setItem(k, v)
  } catch {
    /* private mode: preference applies for this visit only */
  }
}

// The open conversation lives in the URL hash, so reload and back/forward keep it.
// Clean paths: / (home), /c/<id>, /help, /profile. Old #/ links are rewritten to these by index.html.
const sessionFromPath = () => (location.pathname.match(/^\/c\/([0-9a-f-]{36})$/)?.[1] ?? null)
const helpFromPath = () => location.pathname === '/help'
const profileFromPath = () => location.pathname === '/profile'

type UiState = {
  theme: Theme
  sessionId: string | null
  help: boolean // the help page is open over the conversation (or home), which stays where it was
  profile: boolean // the profile page, opened the same way as help
  sidebarOpen: boolean
  active: ActiveCitation | null
  mobileTab: 'chat' | 'document'
  model: string | null // null = server default; validated against /api/models before use
  thinking: string | null // a level, 'off', or null = server default
  setModel: (m: string) => void
  setThinking: (t: string) => void
  toggleTheme: () => void
  /** Open a conversation (null = home). While an answer streams, asks first unless `force` (a deleted one). */
  openSession: (id: string | null, opts?: { force?: boolean }) => void
  openHelp: (open: boolean) => void
  openProfile: (open: boolean) => void
  toggleSidebar: (open?: boolean) => void
  activate: (key: string, n: number, citation: Citation) => void
  setMobileTab: (t: 'chat' | 'document') => void
}

let seq = 0

export const useUi = create<UiState>((set, get) => ({
  theme: read('everydoc.theme') === 'light' ? 'light' : 'dark',
  sessionId: sessionFromPath(),
  help: helpFromPath(),
  profile: profileFromPath(),
  sidebarOpen: read('everydoc.sidebar') !== 'closed',
  active: null,
  mobileTab: 'chat',
  model: read('everydoc.model'),
  thinking: read('everydoc.thinking'),
  setModel: (model) => {
    write('everydoc.model', model)
    set({ model })
  },
  setThinking: (thinking) => {
    write('everydoc.thinking', thinking)
    set({ thinking })
  },
  toggleTheme: () => {
    const theme: Theme = get().theme === 'dark' ? 'light' : 'dark'
    document.documentElement.dataset.theme = theme
    write('everydoc.theme', theme)
    set({ theme })
  },
  openSession: (sessionId, opts) => {
    const leaving = sessionId !== get().sessionId
    if (leaving && !opts?.force && useAnswering.getState().guard(() => get().openSession(sessionId, { force: true }))) return
    if (leaving || get().help || get().profile) history.pushState(null, '', sessionId ? `/c/${sessionId}` : '/')
    set({ sessionId, help: false, profile: false, active: null, mobileTab: 'chat' })
  },
  openHelp: (help) => {
    if (help === get().help) return
    const id = get().sessionId
    history.pushState(null, '', help ? '/help' : id ? `/c/${id}` : '/')
    set({ help, profile: false })
  },
  openProfile: (profile) => {
    if (profile === get().profile) return
    const id = get().sessionId
    history.pushState(null, '', profile ? '/profile' : id ? `/c/${id}` : '/')
    set({ profile, help: false })
  },
  toggleSidebar: (open) => {
    const sidebarOpen = open ?? !get().sidebarOpen
    write('everydoc.sidebar', sidebarOpen ? 'open' : 'closed')
    set({ sidebarOpen })
  },
  // seq makes re-clicking the same citation re-scroll the viewer.
  activate: (key, n, citation) => set({ active: { key, n, citation, seq: ++seq }, mobileTab: 'document' }),
  setMobileTab: (mobileTab) => set({ mobileTab }),
}))

window.addEventListener('popstate', () => {
  const help = helpFromPath()
  const profile = profileFromPath()
  const page = help || profile
  // Back from a conversation to the help or profile page keeps the conversation underneath it.
  useUi.setState((s) => ({ help, profile, sessionId: page ? s.sessionId : sessionFromPath(), active: page ? s.active : null }))
})
