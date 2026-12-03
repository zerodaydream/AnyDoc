import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, type FormatInfo, type HelpOut } from '../../lib/api'
import { useUi } from '../../stores/ui'
import { capFor, sizeNote } from '../home/upload'
import { Sidebar } from '../sessions/Sidebar'
import { HelpPage } from './HelpPage'

// Shape of GET /api/help (backend/api/help_page.py): only formats the server accepts now.
const help: HelpOut = {
  title: 'How EveryDoc reads your files',
  intro: 'Every format is read in its own way.',
  notes: ['Descriptions written by AI are always labelled as such.'],
  formats: [
    { name: 'pdf', label: 'PDF', title: 'PDF', extensions: ['.pdf'], max_mb: 100, limit: 'Up to 100 MB and 500 pages', summary: 'Reports and scans.', how: ['Reads the text with its position.'], ask: ['Summarise section 3.'], notes: ['Up to 500 pages.'] },
    { name: 'video', label: 'Video', title: 'Video', extensions: ['.mp4', '.mov'], max_mb: 500, limit: 'Up to 500 MB and 60 minutes', summary: 'Meeting recordings.', how: ['The soundtrack is transcribed.'], ask: [], notes: [] },
  ],
}
const formats: FormatInfo[] = [
  { name: 'pdf', label: 'PDF', extensions: ['.pdf'], max_mb: 100 },
  { name: 'csv', label: 'CSV', extensions: ['.csv'], max_mb: 100 },
  { name: 'video', label: 'Video', extensions: ['.mp4', '.webm'], max_mb: 500 },
  { name: 'audio', label: 'Audio', extensions: ['.mp3', '.webm'], max_mb: 100 },
]

const wrap = (ui: React.ReactNode) => render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>)

beforeEach(() => {
  history.replaceState(null, '', '/c/11111111-1111-1111-1111-111111111111')
  useUi.setState({ sessionId: '11111111-1111-1111-1111-111111111111', help: false })
  vi.spyOn(api, 'help').mockResolvedValue(help)
})
afterEach(() => {
  vi.restoreAllMocks()
  document.body.replaceChildren()
})

describe('help page', () => {
  it('lists each enabled format with its extensions, cap, how it is read and what to ask', async () => {
    wrap(<HelpPage />)
    expect(await screen.findByRole('heading', { level: 1, name: help.title })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: 'Video' })).toBeTruthy()
    expect(screen.getByRole('list', { name: 'Video file types' }).textContent).toBe('.mp4.mov')
    expect(screen.getByText('Up to 500 MB and 60 minutes')).toBeTruthy() // the server's wording, filled from config
    expect(screen.getByText('Reads the text with its position.')).toBeTruthy()
    expect(screen.getByText('Summarise section 3.')).toBeTruthy()
    expect(screen.getByText(help.notes[0])).toBeTruthy()
    expect(screen.queryByRole('heading', { name: 'XML' })).toBeNull() // only what the server sent
  })

  it('jumps to a format from the index', async () => {
    const spy = vi.fn()
    Element.prototype.scrollIntoView = spy
    wrap(<HelpPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Video' }))
    expect(spy).toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Video' }).getAttribute('aria-current')).toBe('true')
  })

  it('opens from the sidebar over the conversation and goes back to it', async () => {
    vi.spyOn(api, 'sessions').mockResolvedValue([])
    wrap(<Sidebar />)
    fireEvent.click(screen.getByRole('button', { name: 'Help' }))
    expect(useUi.getState().help).toBe(true)
    expect(location.pathname).toBe('/help')
    document.body.replaceChildren()
    wrap(<HelpPage />)
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(useUi.getState()).toMatchObject({ help: false, sessionId: '11111111-1111-1111-1111-111111111111' })
    expect(location.pathname).toBe('/c/11111111-1111-1111-1111-111111111111')
  })

  it('closes when a conversation is opened', () => {
    useUi.getState().openHelp(true)
    useUi.getState().openSession(null)
    expect(useUi.getState().help).toBe(false)
    expect(location.pathname).toBe('/')
  })
})

describe('upload caps', () => {
  it('names the common cap and the formats that differ', () => {
    expect(sizeNote(formats)).toBe('up to 100 MB, Video up to 500 MB')
    expect(sizeNote(formats.slice(0, 2))).toBe('up to 100 MB')
    expect(sizeNote(undefined)).toBe('up to 100 MB')
  })

  it('checks a file against its own format, the larger cap for a shared extension', () => {
    expect(capFor(formats, '.mp4')).toBe(500)
    expect(capFor(formats, '.webm')).toBe(500)
    expect(capFor(formats, '.pdf')).toBe(100)
    expect(capFor(undefined, '.mp4')).toBe(100)
  })
})
