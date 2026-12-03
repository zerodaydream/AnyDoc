import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Citation, DocumentOut, XlsxLocation } from '../../lib/api'
import { useUi } from '../../stores/ui'
import type { ViewerHandle } from '../core/contract'
import { DocumentViewer } from '../core/DocumentViewer'
import { adapters } from '../core/registry'
import { cellInfo, columnLetter, readSheet, widthPx, type SheetJson } from './xlsx'
import XlsxViewer from './XlsxViewer'

// Written by `uv run python -m backend.tests.xlsxgen`: the backend's renditions of the sample workbook.
const FIXTURES = resolve(__dirname, 'fixtures')
const fixture = (name: string) => readFileSync(resolve(FIXTURES, name), 'utf8')
const sheetJson = (i: number) => JSON.parse(fixture(`sheet-${i}.json`)) as SheetJson

let scroll: { top: number; left: number }
let fetched: string[]
beforeEach(() => {
  scroll = { top: 0, left: 0 }
  fetched = []
  // jsdom has no layout: a 600 x 800 viewport that remembers scroll positions.
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(600)
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(800)
  Object.defineProperty(HTMLElement.prototype, 'scrollTop', { configurable: true, get: () => scroll.top, set: (v: number) => (scroll.top = v) })
  Object.defineProperty(HTMLElement.prototype, 'scrollLeft', { configurable: true, get: () => scroll.left, set: (v: number) => (scroll.left = v) })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      fetched.push(url)
      const name = url.split('/').pop()!
      try {
        return new Response(fixture(name), { status: 200, headers: { 'content-type': 'application/json' } })
      } catch {
        return new Response('{}', { status: 404 })
      }
    }),
  )
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  delete (HTMLElement.prototype as Partial<HTMLElement>).scrollTop
  delete (HTMLElement.prototype as Partial<HTMLElement>).scrollLeft
  document.body.replaceChildren()
})

const BASE = '/api/documents/d4/renditions'
/** The rendered body row whose gutter shows spreadsheet row `n` (a pin replaces the number: match the key). */
const rowOf = (c: HTMLElement, n: number) =>
  [...c.querySelectorAll<HTMLElement>('.ad-grid-row')].find((r) => r.dataset.row === String(n)) ?? null
const cells = (row: HTMLElement) => [...row.querySelectorAll<HTMLElement>('[role=gridcell]')]
const loc = (sheet: number, sheet_name: string, row_start: number, row_end: number, col_start: number, col_end: number): XlsxLocation => ({
  kind: 'xlsx',
  sheet,
  sheet_name,
  regions: [{ row_start, row_end, col_start, col_end }],
  rows: row_end - row_start + 1,
})

async function mount() {
  const ref = createRef<ViewerHandle>()
  const onState = vi.fn()
  const view = render(<XlsxViewer src="/f" renditions={BASE} format="xlsx" ref={ref} onState={onState} />)
  await waitFor(() => expect(onState).toHaveBeenCalledWith({ status: 'ready', scale: 1 }))
  return { ...view, ref, onState }
}

describe('xlsx rendition model', () => {
  it('names columns like Excel and converts widths', () => {
    expect([0, 25, 26, 701, 702].map(columnLetter)).toEqual(['A', 'Z', 'AA', 'ZZ', 'AAA'])
    expect(widthPx(8.43)).toBe(64)
  })

  it('reads a sheet: cells, kinds, formulas and what EveryDoc computed', () => {
    const summary = readSheet(sheetJson(1))
    expect(cellInfo(summary, 6, 0)).toMatchObject({ ref: 'A6', text: 'East', kind: 's' })
    const b6 = cellInfo(summary, 6, 1)
    expect(b6.formula).toMatch(/^=SUMIF\(Sales!/)
    expect(b6.status).toBe('computed')
    expect(b6.kind).toBe('n')
    const b12 = cellInfo(summary, 12, 1)
    expect(b12).toMatchObject({ text: '', status: 'uncomputed' })
    expect(b12.reason).toContain('TODAY()')
    expect(cellInfo(summary, 2, 5)).toMatchObject({ text: '', kind: ' ' })
  })
})

describe('XlsxViewer', () => {
  it('is registered for the backend format "xlsx"', () => {
    expect(adapters.xlsx).toBeDefined()
  })

  it('opens the first visible sheet: column letters, spreadsheet rows, only the rows in view', async () => {
    const { container } = await mount()
    expect(fetched).toEqual([`${BASE}/workbook.json`, `${BASE}/sheet-0.json`])
    const head = container.querySelector('.ad-grid-head')!
    expect([...head.querySelectorAll('[role=columnheader]')].map((c) => c.textContent).slice(0, 4)).toEqual(['A', 'B', 'C', 'D'])
    const r4 = rowOf(container, 4)!
    expect(cells(r4).map((c) => c.textContent).slice(0, 3)).toEqual(['INV-1001', '2026-01-05', 'East'])
    expect(cells(r4)[4].dataset.num).toBe('true') // Units
    expect(cells(r4)[2].dataset.num).toBeUndefined()
    expect(cells(rowOf(container, 3)!)[0].dataset.head).toBe('true') // the table's header row is bold
    expect(container.querySelectorAll('.ad-grid-row').length).toBeLessThan(45) // 63 rows on the sheet
  })

  it('draws a merged title once across its columns', async () => {
    const { container } = await mount()
    const merge = container.querySelector<HTMLElement>('.ad-grid-merge [role=gridcell]')!
    expect(merge).toHaveTextContent('Fernleaf Garden Supply - 2026 Sales')
    const widths = sheetJson(0).widths
    const expected = Object.values(widths).reduce((a, w) => a + widthPx(w), 0)
    expect(merge.style.width).toBe(`${expected}px`)
    expect(cells(rowOf(container, 1)!)).toHaveLength(0) // every cell of row 1 is covered by the merge
  })

  it('marks hidden columns and rows instead of dropping them', async () => {
    const { container, ref } = await mount()
    const letters = [...container.querySelectorAll<HTMLElement>('.ad-grid-head [role=columnheader]')]
    expect(letters.find((l) => l.textContent === 'I')!.dataset.hidden).toBe('true')
    act(() => ref.current!.navigateTo(loc(0, 'Sales', 20, 20, 0, 0)))
    await waitFor(() => expect(rowOf(container, 20)).not.toBeNull())
    expect(rowOf(container, 20)!.querySelector<HTMLElement>('[role=rowheader]')!.dataset.hidden).toBe('true')
  })

  it('a citation on another sheet opens it, washes its cells and pins the row', async () => {
    const { container, ref } = await mount()
    act(() => {
      ref.current!.highlight([{ location: loc(1, 'Summary', 6, 6, 0, 1), label: '2' }])
      ref.current!.navigateTo(loc(1, 'Summary', 6, 6, 0, 1))
    })
    await waitFor(() => expect(screen.getByRole('tab', { name: /Summary/ })).toHaveAttribute('aria-selected', 'true'))
    await waitFor(() => expect(container.querySelectorAll('[data-hit=evidence]')).toHaveLength(2))
    expect(rowOf(container, 6)!.querySelector('.ad-grid-pin')).toHaveTextContent('2')
    expect(screen.getByRole('tab', { name: /Summary/ }).querySelector('.ad-xlsx-dot')).not.toBeNull()
    expect(screen.getByLabelText('Selected cell')).toHaveTextContent('A6')
    act(() => ref.current!.clearHighlights())
    expect(container.querySelector('[data-hit]')).toBeNull()
  })

  it('the formula bar shows formulas and says when EveryDoc computed or could not compute a result', async () => {
    const { container } = await mount()
    fireEvent.click(screen.getByRole('tab', { name: /Summary/ }))
    await waitFor(() => expect(rowOf(container, 8)).not.toBeNull())
    const b8 = cells(rowOf(container, 8)!)[1]
    expect(b8.dataset.status).toBe('computed')
    fireEvent.click(b8)
    const bar = screen.getByLabelText('Selected cell')
    expect(bar).toHaveTextContent('B8')
    expect(bar).toHaveTextContent('=SUM(B4:B7)')
    expect(bar).toHaveTextContent('Computed by EveryDoc')
    fireEvent.click(cells(rowOf(container, 12)!)[1])
    expect(bar).toHaveTextContent('=TODAY()')
    expect(bar).toHaveTextContent('Not computed')
  })

  it('hidden sheets are listed and marked', async () => {
    await mount()
    const notes = screen.getByRole('tab', { name: /Notes/ })
    expect(notes.dataset.hidden).toBe('true')
    expect(notes).toHaveAttribute('title', 'Notes (hidden in Excel)')
  })

  it('find marks matches on the sheet and scrolls to the current one', async () => {
    const { container, ref } = await mount()
    act(() => ref.current!.search('INV-1050'))
    await waitFor(() => expect(container.querySelector('[data-find=current]')).toHaveTextContent('INV-1050'))
    expect(scroll.top).toBeGreaterThan(0)
  })

  it('find searches the whole workbook and opens the sheet of the current match', async () => {
    const { container, ref } = await mount()
    act(() => ref.current!.search('Board, January'))
    await waitFor(() => expect(screen.getByRole('tab', { name: /Notes/ })).toHaveAttribute('aria-selected', 'true'))
    await waitFor(() => expect(container.querySelector('[data-find=current]')).toHaveTextContent('Board, January 2026'))
    expect(fetched).toContain(`${BASE}/sheet-2.json`)
  })

  it('zooms and fits the sheet width', async () => {
    const { ref, onState } = await mount()
    act(() => ref.current!.zoom('in'))
    await waitFor(() => expect(onState).toHaveBeenLastCalledWith({ status: 'ready', scale: 1.1 }))
    act(() => ref.current!.zoom('fit-width'))
    await waitFor(() => expect(onState.mock.lastCall![0].scale).toBeLessThanOrEqual(1))
  })

  it('says so when the sheet data is missing', async () => {
    const onState = vi.fn()
    render(<XlsxViewer src="/f" renditions={null} format="xlsx" ref={createRef()} onState={onState} />)
    await waitFor(() => expect(onState).toHaveBeenLastCalledWith({ status: 'error', message: 'This workbook has no sheet data. Upload it again.' }))
  })
})

const xlsxDoc: DocumentOut = {
  id: 'd4',
  title: 'fernleaf',
  filename: 'fernleaf-sales.xlsx',
  format: 'xlsx',
  size_bytes: 1,
  page_count: null,
  extent: '3 sheets, 72 rows',
  version: 1,
  status: 'ready',
  progress: 1,
  stage_detail: null,
  error: null,
  file_url: '/api/documents/d4/file',
  renditions_url: BASE,
  created_at: '2026-11-29T00:00:00Z',
}
const citation: Citation = {
  block_id: 'xlsx:1:4:8:aa',
  quote: 'East | $10,274.30',
  page: null,
  ref: 'Summary!A6:B6',
  location: loc(1, 'Summary', 6, 6, 0, 1),
  match: 'exact',
  score: 100,
  flags: [],
}

describe('citation click-through (xlsx)', () => {
  it('activating a citation opens its sheet and washes the cited cells', async () => {
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <DocumentViewer doc={xlsxDoc} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(rowOf(container, 4)).not.toBeNull())
    act(() => useUi.getState().activate('m1:1', 1, citation))
    await waitFor(() => expect(container.querySelectorAll('[data-hit=evidence]')).toHaveLength(2))
    expect(screen.getByRole('tab', { name: /Summary/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByLabelText('Page number')).toBeNull()
  })
})
