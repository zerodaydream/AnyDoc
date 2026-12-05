import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DocumentOut, MessageOut, SessionOut } from '../../lib/api'
import { useAccount } from '../../stores/account'
import { useUi } from '../../stores/ui'
import { normalise } from '../../viewers/core/area'

// jsdom lays out no text, so a drawn area would read nothing; the area tests stand in its text.
const areaText = vi.hoisted(() => ({ value: '' }))
vi.mock('../../viewers/core/area', async (real) => {
  const mod = await real<typeof import('../../viewers/core/area')>()
  return { ...mod, textIn: (root: HTMLElement, area: DOMRect) => areaText.value || mod.textIn(root, area) }
})
import type { ViewerHandle } from '../../viewers/core/contract'
import { SelectionLayer } from '../../viewers/core/SelectionLayer'
import { toCssBox, toPdfRect } from '../../viewers/pdf/geometry'
import { ChatPanel } from '../chat/ChatPanel'
import { usePlansDialog } from '../plans/plan'
import { AskSelectionButton } from './AskSelectionButton'
import { canAskSelection, selectionBody, useSelection, type Picked } from './store'

const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
const wrap = (ui: React.ReactNode) => render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>)
const picked: Picked = { text: 'Revenue for the third quarter was $4.2 million.', label: 'page 1' }

Element.prototype.scrollIntoView = vi.fn()
beforeEach(() => useSelection.setState({ offer: null, attached: null, focus: 0, drawing: false }))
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

describe('selection on touch screens', () => {
  // jsdom has no PointerEvent: a MouseEvent carrying pointerType is what the layer reads.
  class FakePointer extends MouseEvent {
    pointerType: string
    constructor(type: string, init: MouseEventInit & { pointerType?: string }) {
      super(type, { bubbles: true, cancelable: true, ...init })
      this.pointerType = init.pointerType ?? 'mouse'
    }
  }
  const press = (el: Element, type: string, x: number, y: number) =>
    act(() => {
      el.dispatchEvent(new FakePointer(type, { clientX: x, clientY: y, pointerType: 'touch', button: 0 }))
    })

  function setup() {
    const root = document.createElement('div')
    const page = document.createElement('div')
    root.appendChild(page)
    document.body.appendChild(root)
    page.getBoundingClientRect = () => new DOMRect(0, 0, 400, 600)
    const handle = { current: { areaSurface: () => page } as unknown as ViewerHandle }
    const view = render(<SelectionLayer root={{ current: root }} handle={handle} />)
    return { root, page, view }
  }

  it('a finger drag scrolls (no area) until "Select area" is on; then one drag draws one area', async () => {
    const { root, page, view } = setup()
    press(page, 'pointerdown', 20, 20)
    press(window as never, 'pointermove', 200, 200)
    expect(document.querySelector('.ad-marquee')).toBeNull()
    press(window as never, 'pointerup', 200, 200)

    act(() => useSelection.getState().setDrawing(true))
    expect(root).toHaveClass('ad-drawing') // CSS stops scrolling and text selection under the finger
    press(page, 'pointerdown', 20, 20)
    press(window as never, 'pointermove', 200, 200)
    expect(document.querySelector('.ad-marquee')).not.toBeNull()
    press(window as never, 'pointerup', 200, 200)
    expect(document.querySelector('.ad-marquee')).toBeNull()
    expect(useSelection.getState().drawing).toBe(false) // one area, then the finger scrolls again
    expect(root).not.toHaveClass('ad-drawing')
    await new Promise((r) => setTimeout(r, 0)) // let the drag's one-tick click guard go, as a browser would
    view.unmount()
    root.remove()
  })

  it('a cancelled gesture (the browser took it to scroll) clears the band', () => {
    const { root, page, view } = setup()
    act(() => useSelection.getState().setDrawing(true))
    press(page, 'pointerdown', 20, 20)
    press(window as never, 'pointermove', 200, 200)
    press(window as never, 'pointercancel', 200, 200)
    expect(document.querySelector('.ad-marquee')).toBeNull()
    view.unmount()
    root.remove()
  })

  it('a tap on Ask survives the phone clearing the text selection first, and opens the conversation', () => {
    useUi.setState({ mobileTab: 'document' })
    const { root, view } = setup()
    wrap(<AskSelectionButton />)
    act(() => useSelection.getState().offerAt(picked, 50, 50)) // a text selection: no drawn area
    const ask = screen.getByRole('button', { name: 'Ask about this selection' })
    press(ask, 'pointerdown', 50, 70) // finger on the button...
    act(() => {
      document.dispatchEvent(new Event('selectionchange')) // ...and the phone collapses the selection
    })
    expect(useSelection.getState().offer).not.toBeNull()
    press(ask, 'pointerup', 50, 70)
    act(() => ask.click())
    expect(useSelection.getState().attached).toBe(picked)
    expect(useUi.getState().mobileTab).toBe('chat')
    view.unmount()
    root.remove()
  })

  it('a collapse elsewhere (not on the button) still takes the text offer away', () => {
    const { root, view } = setup()
    act(() => useSelection.getState().offerAt(picked, 50, 50))
    act(() => {
      document.dispatchEvent(new Event('selectionchange'))
    })
    expect(useSelection.getState().offer).toBeNull()
    view.unmount()
    root.remove()
  })

  it('a drawn area stays on a press inside it and goes on a press outside it', async () => {
    const { root, page, view } = setup()
    areaText.value = 'Total 42'
    act(() => useSelection.getState().setDrawing(true))
    press(page, 'pointerdown', 20, 20)
    press(window as never, 'pointermove', 200, 200)
    press(window as never, 'pointerup', 200, 200)
    await new Promise((r) => setTimeout(r, 0))
    expect(useSelection.getState().offer?.picked.text).toBe('Total 42')
    expect(page.querySelector('.ad-ask-area')).not.toBeNull() // outlined on its page
    press(page, 'pointerdown', 100, 100) // inside the area
    expect(useSelection.getState().offer).not.toBeNull()
    press(window as never, 'pointerup', 100, 100)
    press(page, 'pointerdown', 350, 500) // outside it
    expect(useSelection.getState().offer).toBeNull()
    expect(page.querySelector('.ad-ask-area')).toBeNull()
    areaText.value = ''
    view.unmount()
    root.remove()
  })

  it('the Ask button stays when a phone fires resize without a width change (address bar hiding)', () => {
    wrap(<AskSelectionButton />)
    act(() => useSelection.getState().offerAt(picked, 10, 10))
    act(() => {
      window.dispatchEvent(new Event('resize'))
    })
    expect(useSelection.getState().offer).not.toBeNull()
  })
})
