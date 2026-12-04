import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DocumentOut, MessageOut, SessionOut } from '../../lib/api'
import { useAccount } from '../../stores/account'
import { normalise } from '../../viewers/core/area'
import { toCssBox, toPdfRect } from '../../viewers/pdf/geometry'
import { ChatPanel } from '../chat/ChatPanel'
import { usePlansDialog } from '../plans/plan'
import { AskSelectionButton } from './AskSelectionButton'
import { canAskSelection, selectionBody, useSelection, type Picked } from './store'

const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
const wrap = (ui: React.ReactNode) => render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>)
const picked: Picked = { text: 'Revenue for the third quarter was $4.2 million.', label: 'page 1' }

Element.prototype.scrollIntoView = vi.fn()
beforeEach(() => useSelection.setState({ offer: null, attached: null, focus: 0 }))
afterEach(() => {
  vi.unstubAllGlobals()
  useAccount.setState({ me: null } as never)
})

describe('the floating "Ask about this" button', () => {
  it('appears by the pointer and puts the selection on the composer (click or Enter)', async () => {
    wrap(<AskSelectionButton />)
    expect(screen.queryByRole('button', { name: /Ask about this/ })).toBeNull()
    act(() => useSelection.getState().offerAt(picked, 200, 120))
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Ask about this selection' }))
    expect(useSelection.getState().attached).toBe(picked)
    expect(useSelection.getState().focus).toBe(1)
    expect(screen.queryByRole('button', { name: /Ask about this/ })).toBeNull()

    act(() => useSelection.getState().offerAt({ ...picked, text: 'Second' }, 10, 10))
    await user.keyboard('{Enter}')
    expect(useSelection.getState().attached?.text).toBe('Second')
  })

  it('goes away on Escape and leaves what was attached', async () => {
    useSelection.setState({ attached: picked })
    wrap(<AskSelectionButton />)
    act(() => useSelection.getState().offerAt({ ...picked, text: 'Other' }, 10, 10))
    await userEvent.setup().keyboard('{Escape}')
    expect(useSelection.getState().offer).toBeNull()
    expect(useSelection.getState().attached).toBe(picked)
  })

  it('is a Pro feature: on Free it opens the plans page instead', async () => {
    const plan = { plan: 'free', status: 'free', period_end: null, limits: { ask_selection: false }, usage: {}, models: null }
    useAccount.setState({ me: { plan } } as never)
    vi.stubGlobal('fetch', vi.fn(async () => json({ plan })))
    wrap(<AskSelectionButton />)
    act(() => useSelection.getState().offerAt(picked, 10, 10))
    const btn = await screen.findByRole('button', { name: 'Ask about this selection, a Pro feature' })
    expect(btn).toHaveTextContent('Pro')
    await userEvent.setup().click(btn)
    expect(usePlansDialog.getState().open).toBe(true)
    expect(useSelection.getState().attached).toBeNull()
    expect(canAskSelection(null)).toBe(true) // no plans (local): everything is allowed
  })
})

describe('the selection on the composer', () => {
  const session = { id: 's1', title: null, document_id: 'd1', document_title: 'r', document_filename: 'r.pdf', document_status: 'ready' } as SessionOut
  const doc = { id: 'd1', title: 'report', status: 'ready', format: 'pdf' } as DocumentOut

  it('is sent with the next question, shown on it, then cleared', async () => {
    const bodies: Record<string, unknown>[] = []
    let history: MessageOut[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url.endsWith('/messages') && init?.method === 'POST') {
          bodies.push(JSON.parse(String(init.body)))
          history = [{ id: 'u1', role: 'user', content: 'What does this mean?', selection: { label: 'page 1', text: picked.text, area: false } } as MessageOut]
          return new Response('event: meta\ndata: {"message_id":"a1","user_message_id":"u1","route":"selection","blocks":2}\n\n', { headers: { 'Content-Type': 'text/event-stream' } })
        }
        if (url.endsWith('/messages')) return json(history)
        if (url.endsWith('/api/models')) return json({ models: [], default_model: 'm', thinking_levels: [], default_thinking: 'off', max_question_chars: 4000 })
        return json([])
      }),
    )
    wrap(<ChatPanel session={session} doc={doc} />)
    act(() => useSelection.setState({ attached: { ...picked, image: 'AAAA', location: { kind: 'pdf', regions: [{ page: 1, rects: [[1, 2, 3, 4]] }] } } }))
    expect(await screen.findByText(/Asking about · area on page 1/)).toBeInTheDocument()
    const box = screen.getByRole('textbox', { name: /^Ask about/ })
    expect(box).toHaveAttribute('placeholder', 'Ask about the selection…')

    await userEvent.setup().type(box, 'What does this mean?{Enter}')
    await waitFor(() => expect(bodies).toHaveLength(1))
    expect(bodies[0].selection).toEqual({ text: picked.text, label: 'page 1', image: 'AAAA', location: { kind: 'pdf', regions: [{ page: 1, rects: [[1, 2, 3, 4]] }] } })
    expect(useSelection.getState().attached).toBeNull()
    expect(screen.queryByText(/Asking about/)).toBeNull()
    expect(await screen.findByText('Selection on page 1')).toBeInTheDocument() // on the question bubble
  })

  it('can be removed before asking', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => (url.endsWith('/api/models') ? json({ models: [], default_model: 'm', thinking_levels: [], default_thinking: 'off', max_question_chars: 4000 }) : json([]))))
    wrap(<ChatPanel session={session} doc={doc} />)
    act(() => useSelection.setState({ attached: picked }))
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Remove the selection' }))
    expect(useSelection.getState().attached).toBeNull()
  })
})

describe('selection geometry', () => {
  it('sends only what the API takes, capped', () => {
    expect(selectionBody({ text: 'x'.repeat(5000), label: 'l' })).toEqual({ text: 'x'.repeat(4000), label: 'l' })
  })

  it('normalises a drawn box to its surface, clamped', () => {
    const el = document.createElement('div')
    el.getBoundingClientRect = () => new DOMRect(100, 50, 200, 100)
    expect(normalise(el, new DOMRect(150, 75, 100, 200))).toEqual([0.25, 0.25, 0.75, 1])
  })

  it('maps a box on a PDF page back to user space, the inverse of the highlight mapping', () => {
    // A 612 × 792 pt page at scale 1: y flips (PDF origin bottom-left).
    const vp = {
      width: 612,
      height: 792,
      convertToPdfPoint: (x: number, y: number) => [x, 792 - y],
      convertToViewportPoint: (x: number, y: number) => [x, 792 - y],
    }
    const rect = toPdfRect(vp, [0.1, 0.25, 0.5, 0.5])
    expect(rect).toEqual([61.2, 396, 306, 594])
    const css = toCssBox(vp, rect, 0)
    expect([css.left, css.top, css.width, css.height]).toEqual([61.2, 198, 244.8, 198])
  })
})
