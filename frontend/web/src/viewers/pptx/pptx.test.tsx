import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PptxLocation } from '../../lib/api'
import type { ViewerHandle, ViewerState } from '../core/contract'
import { adapters } from '../core/registry'
import { citedSlides, cssBox, fitScale, searchDeck, sections, slideRects, swipe, tabFor, type Deck } from './pptx'
import PptxViewer from './PptxViewer'

// Written by `uv run python -m backend.tests.pptxgen`: the backend's deck.json and blocks of the sample deck.
const FIXTURES = resolve(__dirname, 'fixtures')
const deck = JSON.parse(readFileSync(resolve(FIXTURES, 'deck.json'), 'utf8')) as Deck
const blocks = JSON.parse(readFileSync(resolve(FIXTURES, 'blocks.json'), 'utf8')) as { content: string; location: PptxLocation }[]
const block = (text: string) => blocks.find((b) => b.content.includes(text))!.location

beforeEach(() => {
  localStorage.clear()
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(600)
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1072)
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(deck), { status: 200 })))
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.replaceChildren()
})

async function open() {
  const ref = createRef<ViewerHandle>()
  const states: ViewerState[] = []
  render(<PptxViewer src="/f" renditions="/r" format="pptx" ref={ref} onState={(s) => states.push(s)} />)
  await screen.findByRole('group', { name: /Slide 1: Harbor Lights Annual Review, 1 of 6/ })
  // The ready report comes from an effect after the slide is in the DOM: wait for it, not just the markup.
  await waitFor(() => expect(states[states.length - 1]?.status).toBe('ready'))
  return { ref, states, last: () => states[states.length - 1] }
}

const slideLabel = () => screen.getByRole('group', { name: /, \d of 6$/ }).getAttribute('aria-label')

describe('helpers', () => {
  it('scales slide points to css and picks what to wash', () => {
    expect(cssBox([10, 20, 110, 70], 2, 0)).toEqual({ left: 20, top: 40, width: 200, height: 100 })
    const words = { slide: 2, part: 'slide' as const, rects: [[1, 2, 3, 4]] as [number, number, number, number][], box: [0, 0, 9, 9] as [number, number, number, number] }
    expect(slideRects(words)).toEqual([[1, 2, 3, 4]])
    expect(slideRects({ ...words, rects: [] })).toEqual([[0, 0, 9, 9]]) // no word boxes: the shape's frame
    expect(slideRects({ ...words, part: 'notes' })).toEqual([]) // washed in the panel instead
    expect(tabFor({ ...words, part: 'comment' })).toBe('comments')
    expect(tabFor({ ...words, cells: [{ row_start: 2, row_end: 2, col_start: 1, col_end: 1 }] })).toBe('data')
    expect(tabFor(words)).toBeNull()
  })

  it('finds text on slides, in notes and comments, and lists sections', () => {
    expect(searchDeck(deck, 'GALA')).toEqual([{ slide: 3, where: 'comments', shape: undefined }])
    expect(searchDeck(deck, 'winter').map((m) => [m.slide, m.where])).toEqual([[4, 'notes']])
    expect(searchDeck(deck, '$52,300')[0]).toMatchObject({ slide: 3, where: 'slide' }) // table cells
    expect(searchDeck(deck, 'food pantry')[0]).toMatchObject({ slide: 5, where: 'slide' }) // alt text
    expect(searchDeck(deck, '  ')).toEqual([])
    expect(sections(deck)).toEqual([
      { name: 'Opening', first: 1, count: 2 },
      { name: 'Results', first: 3, count: 3 },
      { name: 'Appendix', first: 6, count: 1 },
    ])
  })

  it('reads swipes and fits slides', () => {
    expect(swipe(-80, 10)).toBe(1)
    expect(swipe(80, 10)).toBe(-1)
    expect(swipe(30, 0)).toBe(0) // too short
    expect(swipe(-80, 70)).toBe(0) // mostly vertical: scrolling, not turning
    expect(fitScale({ width: 960, height: 540 }, 960, 1000)).toBe(1)
    expect(fitScale({ width: 960, height: 540 }, 2000, 270)).toBe(0.5)
    const marks = citedSlides([
      { location: block('12,480'), label: '1' },
      { location: block('winter'), label: '2' },
    ])
    expect([...marks]).toEqual([[2, '1'], [4, '2']])
  })
})

describe('PptxViewer', () => {
  it('is registered for the pptx format', () => {
    expect(adapters.pptx).toBeDefined()
  })

  it('turns slides with the paddles, keys and the page box, and stops at the ends', async () => {
    const { ref, last } = await open()
    expect(last()).toMatchObject({ status: 'ready', page: 1, pages: 6, mode: 'slides' })
    const prev = screen.getByRole('button', { name: 'Previous slide' })
    const next = screen.getByRole('button', { name: 'Next slide' })
    expect(prev).toBeDisabled()
    fireEvent.click(next)
    expect(slideLabel()).toMatch(/^Slide 2: Volunteer program/)
    fireEvent.click(prev)
    expect(slideLabel()).toMatch(/^Slide 1:/)
    const root = screen.getByLabelText('Presentation')
    fireEvent.keyDown(root, { key: 'ArrowRight' })
    fireEvent.keyDown(root, { key: 'ArrowRight' })
    expect(slideLabel()).toMatch(/^Slide 3: Donations by region/)
    fireEvent.keyDown(root, { key: 'End' })
    expect(slideLabel()).toMatch(/^Slide 6: Board appendix/)
    expect(screen.getByRole('button', { name: 'Next slide' })).toBeDisabled()
    expect(screen.getByText('Hidden in the slide show')).toBeInTheDocument()
    expect(screen.getByText('Simplified layout')).toBeInTheDocument() // no render in the fixture
    act(() => ref.current!.goToPage(2))
    expect(last()).toMatchObject({ page: 2 })
    fireEvent.click(screen.getAllByRole('button', { name: /Slide 4: Meals served/ })[0]) // filmstrip
    expect(slideLabel()).toMatch(/^Slide 4:/)
  })

  it('washes a cited shape and pins its number; marks the slide in the filmstrip', async () => {
    const { ref } = await open()
    const loc = block('12,480')
    act(() => {
      ref.current!.highlight([{ location: loc, label: '1' }])
      ref.current!.navigateTo(loc)
    })
    expect(slideLabel()).toMatch(/^Slide 2:/)
    const marks = document.querySelectorAll('.ad-stage .ad-hl:not(.ad-pin)')
    expect(marks).toHaveLength(1)
    expect(marks[0]).toHaveAttribute('data-frame') // fixture has no render: the shape's frame
    expect(document.querySelector('.ad-stage .ad-pin')?.textContent).toBe('1')
    expect(document.querySelector('[data-slide="2"] .ad-strip-cite')?.textContent).toBe('1')
    act(() => ref.current!.clearHighlights())
    expect(document.querySelectorAll('.ad-stage .ad-hl')).toHaveLength(0)
  })

  it('opens notes, comments and chart data for citations there, with the exact text marked', async () => {
    const { ref } = await open()
    const notes = block('winter shelter')
    const n = notes.regions[0]
    act(() => {
      ref.current!.highlight([{ location: notes, label: '1' }])
      ref.current!.navigateTo(notes)
    })
    expect(screen.getByRole('tab', { name: /Notes/ })).toHaveAttribute('aria-selected', 'true')
    expect(document.querySelector('.ad-mark-inline[data-kind="evidence"]')?.textContent).toBe(
      'Q4 includes the winter shelter week.'.slice(n.char_start!, n.char_end!),
    )
    expect(document.querySelectorAll('.ad-stage .ad-hl')).toHaveLength(0) // notes aren't on the slide

    const comment = block('gala')
    act(() => {
      ref.current!.highlight([{ location: comment, label: '2' }])
      ref.current!.navigateTo(comment)
    })
    expect(screen.getByRole('tab', { name: /Comments/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('Ilse Varga')).toBeInTheDocument()

    const chart: PptxLocation = {
      kind: 'pptx',
      regions: [{ ...block('Columns: Category').regions[0], rects: [], cells: [{ row_start: 5, row_end: 5, col_start: 2, col_end: 2 }] }],
    }
    act(() => {
      ref.current!.highlight([{ location: chart, label: '3' }])
      ref.current!.navigateTo(chart)
    })
    expect(screen.getByRole('tab', { name: /Data/ })).toHaveAttribute('aria-selected', 'true')
    const hit = document.querySelectorAll('.ad-data [data-hit]')
    expect([...hit].map((c) => c.textContent)).toEqual(['2950'])
  })

  it('finds across slides, notes and comments, and steps through matches', async () => {
    const { ref } = await open()
    act(() => ref.current!.search('Q4'))
    expect(slideLabel()).toMatch(/^Slide 4:/)
    expect(document.querySelector('.ad-find')).not.toBeNull() // the chart holding "Q4"
    act(() => ref.current!.search('Q4'))
    expect(screen.getByRole('tab', { name: /Notes/ })).toHaveAttribute('aria-selected', 'true') // then its notes
    expect(document.querySelector('.ad-mark-inline[data-kind="find"]')?.textContent).toBe('Q4')
    act(() => ref.current!.search('Q4', true))
    expect(document.querySelector('.ad-find')).not.toBeNull()
  })

  it('switches to the grid and the outline, and back to a picked slide', async () => {
    const { ref, last } = await open()
    act(() => ref.current!.setMode!('grid'))
    expect(last()).toMatchObject({ mode: 'grid' })
    fireEvent.click(screen.getByRole('listitem', { name: /Donations by region/ }))
    expect(last()).toMatchObject({ mode: 'slides', page: 3 })
    act(() => ref.current!.setMode!('outline'))
    expect(screen.getByText('Notes: Q4 includes the winter shelter week.')).toBeInTheDocument()
    expect(screen.getByText('Picture: Photo of the new harbor food pantry')).toBeInTheDocument()
  })

  it('remembers whether the panel is open', async () => {
    await open()
    fireEvent.click(screen.getByRole('button', { name: 'Hide notes panel' }))
    expect(screen.queryByRole('tablist')).toBeNull()
    expect(localStorage.getItem('everydoc.pptxPanel')).toBe('closed')
  })

  it('reports a missing rendition folder as an error', () => {
    const states: ViewerState[] = []
    render(<PptxViewer src="/f" renditions={null} format="pptx" ref={createRef()} onState={(s) => states.push(s)} />)
    expect(states[states.length - 1]).toMatchObject({ status: 'error' })
  })
})
