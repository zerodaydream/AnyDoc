import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CitationMark } from '../../features/citations/Citations'
import type { Citation, DocumentOut, ImageLocation } from '../../lib/api'
import type { ViewerHandle, ViewerState } from '../core/contract'
import { DocumentViewer } from '../core/DocumentViewer'
import { adapters } from '../core/registry'
import { fitScale, inside, isFrame, joinLines, searchOcr, shownSize, turned, uprightTurn, type OcrDoc, type OcrWord } from './image'
import ImageViewer from './ImageViewer'

// Shape written by backend/extraction/formats/image/extractor.py (ocr.json).
const w = (t: string, c: number, x0: number, y0: number, x1: number, y1: number): OcrWord => [t, c, x0, y0, x1, y1]
const doc: OcrDoc = {
  pages: [
    {
      page: 1, image: 'page-1.webp', w: 1000, h: 500, rotation: 0, chars: 30, unread: 1,
      lines: [
        { conf: 0.99, words: [w('Rent', 0.99, 0.1, 0.1, 0.2, 0.15), w('due', 0.98, 0.21, 0.1, 0.28, 0.15), w('$1,250.00', 0.97, 0.29, 0.1, 0.45, 0.15)] },
        { conf: 0.7, words: [w('Signed', 0.95, 0.1, 0.3, 0.2, 0.35), w('Okafr', 0.41, 0.21, 0.3, 0.3, 0.35)] },
      ],
    },
    { page: 2, image: 'page-2.webp', w: 500, h: 1000, rotation: 90, chars: 4, unread: 0, lines: [{ conf: 0.9, words: [w('Wren', 0.9, 0.4, 0.1, 0.45, 0.3)] }] },
  ],
}
const loc = (rects: [number, number, number, number][], page = 1): ImageLocation => ({ kind: 'image', regions: [{ page, rects }] })

beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(600)
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1048)
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(doc), { status: 200 })))
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.replaceChildren()
})

async function open() {
  const ref = createRef<ViewerHandle>()
  const states: ViewerState[] = []
  render(<ImageViewer src="/f" renditions="/r" format="image" ref={ref} onState={(s) => states.push(s)} />)
  const first = await screen.findByAltText('Page 1')
  expect(states[states.length - 1]?.status).toBe('loading') // nothing to show until the first image is decoded
  fireEvent.load(first) // jsdom never loads images
  await waitFor(() => expect(states[states.length - 1]?.status).toBe('ready'))
  return { ref, last: () => states[states.length - 1] }
}

describe('helpers', () => {
  it('turns sideways pages upright and sizes them as shown', () => {
    expect(uprightTurn(doc.pages[0])).toBe(0)
    expect(uprightTurn(doc.pages[1])).toBe(270) // OCR found it turned 90° clockwise: show it 90° back
    expect(uprightTurn(doc.pages[1], 90)).toBe(0)
    expect(shownSize(doc.pages[1], 270, 0.5)).toEqual({ w: 500, h: 250 })
    expect(fitScale(doc, { 1: 0, 2: 270 }, 500)).toBe(0.5) // the widest shown page is 1000 px
  })

  it('finds words across a line, case-insensitively, as one box', () => {
    expect(searchOcr(doc, 'DUE $1,250')).toEqual([{ page: 1, rect: [0.21, 0.1, 0.45, 0.15] }])
    expect(searchOcr(doc, 'wren')).toEqual([{ page: 2, rect: [0.4, 0.1, 0.45, 0.3] }])
    expect(searchOcr(doc, '  ')).toEqual([])
    expect(inside(doc.pages[0].lines[0].words[0], [[0, 0, 0.5, 0.5]])).toBe(true)
    expect(isFrame([0, 0, 1, 1]) && !isFrame([0.1, 0.1, 0.3, 0.3])).toBe(true)
  })

  it('maps rects onto a turned page and joins them per screen line', () => {
    expect(turned([0.1, 0.2, 0.3, 0.4], 90)).toEqual([0.6, 0.1, 0.8, 0.3]) // top-left corner moves to the top right
    expect(turned([0.1, 0.2, 0.3, 0.4], 270)).toEqual([0.2, 0.7, 0.4, 0.9])
    expect(turned([0.1, 0.2, 0.3, 0.4], 180)).toEqual([0.7, 0.6, 0.9, 0.8])
    // Words of one sideways line stack vertically in the image; turned upright they form one screen line.
    const words: [number, number, number, number][] = [[0.4, 0.1, 0.45, 0.2], [0.4, 0.22, 0.45, 0.3]]
    expect(joinLines(words.map((r) => turned(r, 270)))).toHaveLength(1)
  })
})

describe('ImageViewer', () => {
  it('is registered for the image format and reports pages and modes', async () => {
    expect(adapters.image).toBeDefined()
    const { last } = await open()
    expect(last()).toMatchObject({ status: 'ready', page: 1, pages: 2, mode: 'image' })
    expect(last().modes?.map((m) => m.id)).toEqual(['image', 'text'])
    expect(screen.getByAltText('Page 1').getAttribute('src')).toBe('/r/page-1.webp')
  })

  it('washes cited words by percent box, pins the numeral, and dashes AI readings', async () => {
    const { ref } = await open()
    act(() => ref.current!.highlight([
      { location: loc([[0.29, 0.1, 0.45, 0.15]]), label: '2' },
      { location: loc([[0.21, 0.3, 0.3, 0.35]]), ai: true },
    ]))
    const marks = document.querySelectorAll<HTMLElement>('.ad-hl:not(.ad-pin)')
    expect(marks).toHaveLength(2)
    expect(marks[0].style.left).toBe('29%')
    expect(marks[0].style.width).toBe('16%')
    expect(marks[1].dataset.ai).toBe('true')
    expect(document.querySelector('.ad-pin')!.textContent).toBe('2')
    act(() => ref.current!.clearHighlights())
    expect(document.querySelectorAll('.ad-hl')).toHaveLength(0)
  })

  it('outlines a whole-picture citation instead of washing it', async () => {
    const { ref } = await open()
    act(() => ref.current!.highlight([{ location: loc([[0, 0, 1, 1]]), ai: true }]))
    expect(document.querySelector<HTMLElement>('.ad-hl')!.dataset.frame).toBe('true')
  })

  it('shows a sideways page upright and rotates on request', async () => {
    const { ref } = await open()
    const sheets = document.querySelectorAll<HTMLElement>('.ad-img-sheet')
    expect(sheets[1].style.transform).toContain('rotate(270deg)')
    // Evidence on the turned page is drawn upright in screen space, outside the rotated sheet.
    act(() => ref.current!.highlight([{ location: loc([[0.4, 0.1, 0.45, 0.3]], 2), label: '1' }]))
    const mark = document.querySelector<HTMLElement>('[data-page="2"] .ad-img-marks .ad-hl:not(.ad-pin)')!
    expect(mark.closest('.ad-img-sheet')).toBeNull()
    expect([mark.style.left, mark.style.top]).toEqual(['10%', '55%'])
    fireEvent.click(screen.getByRole('button', { name: 'Rotate page 1' }))
    expect(document.querySelectorAll<HTMLElement>('.ad-img-sheet')[0].style.transform).toContain('rotate(90deg)')
  })

  it('keeps an invisible, selectable text layer over the image', async () => {
    await open()
    const word = screen.getByText('$1,250.00')
    expect(word.closest('.ad-img-text')).not.toBeNull()
    expect(word.style.left).toBe('29%')
  })

  it('finds text and steps through matches', async () => {
    const { ref } = await open()
    act(() => ref.current!.search('rent'))
    expect(document.querySelector<HTMLElement>('.ad-find')!.style.left).toBe('10%')
    act(() => ref.current!.search('nothing like this'))
    expect(document.querySelector('.ad-find')).toBeNull()
  })

  it('Text mode lists what OCR read, marks low-confidence words and washes cited ones', async () => {
    const { ref, last } = await open()
    act(() => ref.current!.setMode!('text'))
    await waitFor(() => expect(last().mode).toBe('text'))
    const low = screen.getByText('Okafr')
    expect(low.className).toContain('ad-img-low')
    expect(low.getAttribute('title')).toBe('Low confidence (41%)')
    act(() => ref.current!.highlight([{ location: loc([[0.28, 0.09, 0.46, 0.16]]) }]))
    expect(screen.getByText('$1,250.00').className).toContain('ad-img-hit')
    expect(screen.getByText('Rent').className).not.toContain('ad-img-hit')
    expect(screen.getByRole('region', { name: 'Page 2 text' })).toBeDefined()
  })

  it('explains a missing rendition', async () => {
    const states: ViewerState[] = []
    render(<ImageViewer src="/f" renditions={null} format="image" ref={createRef()} onState={(s) => states.push(s)} />)
    await waitFor(() => expect(states[states.length - 1]?.status).toBe('error'))
  })
})

describe('AI readings in answers', () => {
  it('labels the citation pill as read by AI vision', () => {
    const citation: Citation = {
      block_id: 'img:1:ink0', quote: 'Signature (appears to read: J. Okafor)', page: 1, ref: 'the image',
      location: loc([[0.2, 0.3, 0.4, 0.4]]), match: 'exact', score: 100, flags: ['ai_vision'],
    }
    render(<CitationMark id="m" n={1} citation={citation} />)
    const pill = screen.getByRole('button', { name: 'Citation 1, the image, read by AI vision' })
    expect(pill.getAttribute('title')).toBe('Read by AI from a picture: check the original')
    expect(pill.className).toContain('outline-dashed')
  })
})

describe('while the image is still being processed', () => {
  const imageDoc: DocumentOut = {
    id: 'd9', title: 'receipt', filename: 'receipt.png', format: 'image', size_bytes: 1, page_count: null, extent: null,
    version: 1, status: 'processing', progress: 0.4, stage_detail: 'Reading the file', error: null,
    file_url: '/api/documents/d9/file', renditions_url: null, created_at: '2026-11-30T00:00:00Z',
  }
  const view = (doc: DocumentOut) => (
    <QueryClientProvider client={new QueryClient()}>
      <DocumentViewer doc={doc} />
    </QueryClientProvider>
  )

  it('shows a preparing state, not an error, then the image once ready', async () => {
    const { rerender } = render(view(imageDoc))
    expect(screen.getByRole('status')).toHaveTextContent('Preparing your image')
    expect(screen.getByRole('status')).toHaveTextContent('Reading the file')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(document.querySelector('.ad-prep-scan')).not.toBeNull()
    const controls = () => [screen.getByLabelText('Find in document'), screen.getByLabelText('Zoom in'), screen.getByLabelText('Zoom out'), screen.getByLabelText('Fit to width')]
    controls().forEach((c) => expect(c).toBeDisabled()) // nothing to find or zoom yet
    const bar = screen.getByRole('progressbar', { name: 'Processing progress' })
    expect(bar).toHaveAttribute('aria-valuenow', '40')
    expect(screen.getByRole('status')).toHaveTextContent('40%')
    rerender(view({ ...imageDoc, status: 'ready', progress: 1, stage_detail: null, renditions_url: '/r' }))
    // Processing done, image still downloading: the sheet stays (no blank page), with a running bar.
    const img = await screen.findByAltText('Page 1')
    expect(screen.getByRole('status')).toHaveTextContent('Opening your image')
    expect(screen.getByRole('progressbar', { name: 'Loading the preview' })).not.toHaveAttribute('aria-valuenow')
    expect(document.querySelector('.ad-prep-delayed')).toBeNull() // straight after preparing: no fade gap
    fireEvent.load(img)
    await waitFor(() => expect(screen.queryByRole('status')).toBeNull())
    controls().forEach((c) => expect(c).toBeEnabled())
  })

  it('early stages still move the bar', () => {
    render(view({ ...imageDoc, status: 'queued', progress: 0, stage_detail: 'Waiting to start' }))
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '7')
  })

  it('says there is no preview when processing failed', () => {
    render(view({ ...imageDoc, status: 'failed' }))
    expect(screen.getByRole('status')).toHaveTextContent('No preview for this file')
    expect(document.querySelector('.ad-prep-scan')).toBeNull()
  })
})
