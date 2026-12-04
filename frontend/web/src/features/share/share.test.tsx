import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { PopMenu } from '../../components/ui/PopMenu'
import { Toaster } from '../../components/ui/Toaster'
import { api, type PublicShare, type ShareOut } from '../../lib/api'
import { useAccount } from '../../stores/account'
import { useToast } from '../../stores/toast'
import { ManageLinksDialog } from './ManageLinksDialog'
import { ShareDialog } from './ShareDialog'
import { SharedView } from './SharedView'
import { useSharedLinks } from './store'
import { useShareThread } from './useShareThread'
import { ShareDocumentConfirm } from './ShareDocumentConfirm'

vi.mock('../../viewers/core/DocumentViewer', () => ({ DocumentViewer: () => <div>Document viewer</div> }))

const link = (over: Partial<ShareOut> = {}): ShareOut => ({
  id: 'l1',
  token: 'tok_abcdefghijklmnop',
  kind: 'message',
  access: 'sources',
  theme: 'dark',
  title: 'Q3 revenue',
  created_at: '2026-12-02T10:00:00Z',
  expires_at: '2027-01-01T10:00:00Z',
  ...over,
})
const wrap = (ui: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>)

let copied: string[] = []
beforeEach(() => {
  copied = []
  useToast.setState({ toast: null })
  useSharedLinks.setState({ open: false })
  useAccount.setState({ me: null })
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: vi.fn(async (t: string) => void copied.push(t)) } })
})

describe('sharing one answer', () => {
  it('Create link shows a spinner beside it, then copies the link and says Copied', async () => {
    let resolve!: (l: ShareOut) => void
    const create = vi.spyOn(api, 'createShare').mockReturnValue(new Promise((r) => (resolve = r)))
    wrap(<ShareDialog sessionId="s" messageId="m" title="Revenue chat" question="Q3 revenue?" segments={[{ text: 'It was $4.2M.', citations: [] }]} onClose={vi.fn()} />)
    expect(screen.getByRole('dialog', { name: 'Revenue chat' })).toHaveTextContent('Q3 revenue?')
    await userEvent.click(screen.getByRole('button', { name: 'Create link' }))
    expect(create).toHaveBeenCalledWith('s', 'm', 'sources')
    expect(screen.getByRole('status')).toHaveTextContent('Creating link')
    await act(async () => resolve(link()))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
    expect(copied).toEqual([`${location.origin}/s/tok_abcdefghijklmnop?theme=dark`]) // opens in the sharer's theme
    expect(screen.getByText(/until January 1, 2027/)).toBeInTheDocument()
  })
})

function ShareRow() {
  const t = useShareThread('s')
  return <PopMenu label="Options for Chat" trigger="…" items={[{ label: 'Share', icon: <span />, onSelect: () => void t.share(), busy: t.busy === 'sources', keepOpen: true }]} />
}

describe('sharing a conversation from its menu', () => {
  it('the item spins while the link is made, then the menu closes and a toast offers Manage links', async () => {
    let resolve!: (l: ShareOut) => void
    vi.spyOn(api, 'createShare').mockReturnValue(new Promise((r) => (resolve = r)))
    wrap(
      <>
        <ShareRow />
        <Toaster />
      </>,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Options for Chat' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Share' }))
    expect(screen.getByRole('menuitem', { name: 'Share' })).toHaveAttribute('aria-busy', 'true')
    await act(async () => resolve(link({ kind: 'thread' })))
    const toast = await screen.findByRole('status')
    expect(toast).toHaveTextContent('Public link copied')
    expect(screen.queryByRole('menu')).toBeNull()
    expect(copied).toHaveLength(1)
    await userEvent.click(within(toast).getByRole('button', { name: 'Manage links' }))
    expect(useSharedLinks.getState().open).toBe(true)
  })
})

describe('managing shared links', () => {
  it('lists links, deletes one, and deletes all after a confirm', async () => {
    vi.spyOn(api, 'shares').mockResolvedValue([link(), link({ id: 'l2', token: 'tok_qrstuvwxyz123456', kind: 'thread', title: 'Whole chat' })])
    const one = vi.spyOn(api, 'deleteShare').mockResolvedValue({ deleted: 1 })
    const all = vi.spyOn(api, 'deleteAllShares').mockResolvedValue({ deleted: 1 })
    useSharedLinks.setState({ open: true })
    wrap(<ManageLinksDialog />)
    expect(await screen.findByRole('link', { name: 'Whole chat' })).toHaveAttribute('href', `${location.origin}/s/tok_qrstuvwxyz123456?theme=dark`)
    expect(screen.getByText('Conversation')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Delete link Q3 revenue' }))
    expect(one).toHaveBeenCalledWith('l1')
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Q3 revenue' })).toBeNull())
    await userEvent.click(screen.getByRole('button', { name: 'Delete all shared links' }))
    expect(all).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Delete all' }))
    expect(all).toHaveBeenCalled()
    expect(await screen.findByText('You have no shared links.')).toBeInTheDocument()
  })
})

describe('the public page', () => {
  const pub: PublicShare = {
    kind: 'message',
    access: 'sources',
    document: null,
    theme: 'dark',
    title: 'Q3 revenue',
    document_title: 'Report.pdf',
    document_format: 'pdf',
    created_at: '2026-12-02T10:00:00Z',
    expires_at: '2027-01-01T10:00:00Z',
    messages: [
      { id: 'q', role: 'user', content: 'What was Q3 revenue?' },
      {
        id: 'a',
        role: 'assistant',
        status: 'answered',
        segments: [
          {
            text: 'Revenue was $4.2M.',
            citations: [
              {
                block_id: 's0-0',
                quote: 'revenue of $4.2M',
                page: 3,
                ref: 'page 3',
                location: { kind: 'shared', regions: [] } as never,
                match: 'exact',
                score: 100,
                flags: [],
                passage: { before: 'In Q3 we saw ', quote: 'revenue of $4.2M', after: ', up 12%.' },
              },
            ],
          },
        ],
      },
    ],
  }

  it('shows the conversation with every source open: the passage, its quote marked', async () => {
    vi.spyOn(api, 'publicShare').mockResolvedValue(pub)
    wrap(<SharedView token="tok_abcdefghijklmnop" />)
    expect(await screen.findByRole('heading', { name: 'Q3 revenue' })).toBeInTheDocument()
    expect(screen.getByText('What was Q3 revenue?')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Try EveryDoc' })).toHaveAttribute('target', '_blank') // keeps the shared page open
    expect(screen.getByTitle('Report.pdf')).toHaveTextContent('Report.pdf') // the extension is always shown
    expect(screen.getByText(/pdf itself isn’t shared/)).toBeInTheDocument()
    // Sources are open from the start: no click needed.
    expect(screen.getByRole('heading', { name: /Sources found in the pdf/ })).toHaveTextContent('· 1')
    expect(screen.getByText('revenue of $4.2M', { selector: 'mark' })).toBeInTheDocument()
    expect(screen.getByText(/In Q3 we saw/)).toBeInTheDocument()
  })

  it('typesets LaTeX in the passage around a quote, not only in the quote', async () => {
    const c = pub.messages[1] as Extract<(typeof pub.messages)[number], { role: 'assistant' }>
    const cite = { ...c.segments[0].citations[0], passage: { before: 'is defined as \\mathcal {L}_1 = \\| x \\|_1, ', quote: 'revenue of $4.2M', after: '' } }
    vi.spyOn(api, 'publicShare').mockResolvedValue({ ...pub, messages: [pub.messages[0], { ...c, segments: [{ ...c.segments[0], citations: [cite] }] }] })
    const { container } = wrap(<SharedView token="tok_abcdefghijklmnop" />)
    await waitFor(() => expect(container.querySelector('button[aria-label^="Source 1"] .katex')).not.toBeNull())
    expect(container.querySelector('button[aria-label^="Source 1"]')?.textContent).not.toContain('\\mathcal')
  })

  it('typesets a formula whose quote was cut inside a command (older shares)', async () => {
    const c = pub.messages[1] as Extract<(typeof pub.messages)[number], { role: 'assistant' }>
    const quote = 'mathcal {L}_{\\text {CE}}^{H} &= -\\frac {1}{K} \\sum _{i=1}^K y_{i,j} \\log (p_{i,j}^'
    const passage = { before: '\\begin {aligned} \\', quote, after: 'h), \\\\ \\mathcal {L}_{\\text {CE}}^{L} &= -\\frac {1}{K} \\log (p_{i,j}^l), \\end {aligned}' }
    const cite = { ...c.segments[0].citations[0], quote, passage }
    vi.spyOn(api, 'publicShare').mockResolvedValue({ ...pub, messages: [pub.messages[0], { ...c, segments: [{ ...c.segments[0], citations: [cite] }] }] })
    const { container } = wrap(<SharedView token="tok_abcdefghijklmnop" />)
    const card = () => container.querySelector('button[aria-label^="Source 1"]')!
    await waitFor(() => expect(card().querySelector('mark .katex')).not.toBeNull())
    const plain = card().cloneNode(true) as HTMLElement
    plain.querySelectorAll('.katex').forEach((k) => k.remove())
    expect(plain.textContent).not.toMatch(/mathcal|\\end|\bh\)/) // no bare command name, no stray "h)" after the mark
  })

  it('opens in the theme it was shared in; a switch by the viewer lasts for that tab', async () => {
    vi.spyOn(api, 'publicShare').mockResolvedValue({ ...pub, theme: 'light' })
    document.documentElement.dataset.theme = 'dark'
    localStorage.setItem('everydoc.theme', 'dark')
    wrap(<SharedView token="tok_abcdefghijklmnop" />)
    expect(await screen.findByRole('button', { name: 'Switch to dark theme' })).toBeInTheDocument()
    expect(document.documentElement.dataset.theme).toBe('light') // the sharer's, not this browser's app theme
    await userEvent.click(screen.getByRole('button', { name: 'Switch to dark theme' }))
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(sessionStorage.getItem('everydoc.shareTheme:tok_abcdefghijklmnop')).toBe('dark') // this tab only
  })

  it('names the file by its type, as the composer does', async () => {
    vi.spyOn(api, 'publicShare').mockResolvedValue({ ...pub, document_format: 'audio' })
    wrap(<SharedView token="tok_abcdefghijklmnop" />)
    expect(await screen.findByRole('heading', { name: /Sources found in the recording/ })).toBeInTheDocument()
    expect(screen.getByText(/recording itself isn’t shared/)).toBeInTheDocument()
  })

  it('a document link shows the viewer beside the chat', async () => {
    const document = { id: 'd', filename: 'Report.pdf', file_url: '/api/public/shares/tok/file' } as never
    vi.spyOn(api, 'publicShare').mockResolvedValue({ ...pub, access: 'document', document })
    wrap(<SharedView token="tok_abcdefghijklmnop" />)
    expect(await screen.findByText('Document viewer')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Download' })).toBeNull() // only in the viewer's toolbar
    expect(screen.getByText(/shared with its pdf/)).toBeInTheDocument()
  })

  it('says plainly when a link has expired or was deleted', async () => {
    vi.spyOn(api, 'publicShare').mockRejectedValue(new Error('404'))
    wrap(<SharedView token="tok_abcdefghijklmnop" />)
    expect(await screen.findByRole('heading', { name: 'This link isn’t available' })).toBeInTheDocument()
  })
})

const dialog = () =>
  wrap(<ShareDialog sessionId="s" messageId="m" title="Revenue chat" question="Q3 revenue?" segments={[{ text: 'It was $4.2M.', citations: [] }]} onClose={vi.fn()} />)

describe('choosing what a link shares', () => {
  it('Pro picks sources or the whole document; the document choice warns first', async () => {
    const create = vi.spyOn(api, 'createShare').mockResolvedValue(link({ access: 'document' }))
    dialog()
    expect(screen.getByRole('radio', { name: /Sources only/ })).toHaveAttribute('aria-checked', 'true')
    expect(screen.queryByRole('note')).toBeNull()
    await userEvent.click(screen.getByRole('radio', { name: /With the document/ }))
    expect(screen.getByRole('note')).toHaveTextContent('view and download the whole file for 7 days')
    await userEvent.click(screen.getByRole('button', { name: 'Create link with document' }))
    expect(create).toHaveBeenCalledWith('s', 'm', 'document')
  })

  it('Free accounts see no choice: links share sources only', () => {
    const plan = { plan: 'free' as const, status: 'free', period_end: null, limits: { share_document: false }, usage: {}, models: null }
    useAccount.setState({ me: { email: 'a@b.co', username: 'ada', workspace_id: 'w', provider: 'supabase', plan } })
    dialog()
    expect(screen.queryByRole('radiogroup')).toBeNull()
    expect(screen.getByRole('button', { name: 'Create link' })).toBeInTheDocument()
  })

  it('one Share item opens the two choices inside the menu', async () => {
    const sources = vi.fn()
    render(
      <PopMenu
        label="Options"
        trigger="o"
        items={[{ label: 'Share', icon: <span />, children: [{ label: 'Sources only', icon: <span />, onSelect: sources }, { label: 'With document', icon: <span />, onSelect: vi.fn() }] }]}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Options' }))
    expect(screen.queryByRole('menuitem', { name: 'Sources only' })).toBeNull()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Share' }))
    expect(screen.getByRole('menuitem', { name: 'Share' })).toHaveAttribute('aria-expanded', 'true')
    await userEvent.click(screen.getByRole('menuitem', { name: 'Sources only' }))
    expect(sources).toHaveBeenCalled()
  })

  it('sharing a conversation with its document asks once', async () => {
    const confirm = vi.fn()
    render(<ShareDocumentConfirm title="Q3 chat" busy={false} onCancel={vi.fn()} onConfirm={confirm} />)
    expect(screen.getByRole('dialog', { name: 'Share with the document?' })).toHaveTextContent('download the whole file for 7 days')
    await userEvent.click(screen.getByRole('button', { name: 'Create link with document' }))
    expect(confirm).toHaveBeenCalled()
  })

  it('Shared links marks which links include the document', async () => {
    vi.spyOn(api, 'shares').mockResolvedValue([link({ access: 'document', title: 'Whole file' })])
    useSharedLinks.setState({ open: true })
    wrap(<ManageLinksDialog />)
    expect(await screen.findByText('Document')).toBeInTheDocument()
  })
})
