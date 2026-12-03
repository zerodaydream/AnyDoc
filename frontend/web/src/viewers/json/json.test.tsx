import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Citation, DocumentOut, JsonLocation, JsonRegion } from '../../lib/api'
import { useUi } from '../../stores/ui'
import type { ViewerHandle } from '../core/contract'
import { DocumentViewer } from '../core/DocumentViewer'
import { adapters } from '../core/registry'
import { decodeText } from '../text/text'
import { codePointOffset, findNodes, initialExpanded, nodeTextRegion, parseJson, pathOf, preview, resolveRegion, step, visibleRows } from './json'
import JsonViewer from './JsonViewer'

// Written by `uv run python -m backend.tests.jsongen`: edge files + the backend parser's nodes for each.
const FIXTURES = resolve(__dirname, 'fixtures')
const raw = (name: string) => readFileSync(resolve(FIXTURES, name))
const buf = (name: string) => {
  const b = raw(name)
  return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength) as ArrayBuffer
}
type Expected = Record<string, { syntax: string; nodes: [string, string, number, number, number, string | null][] }>
const expected = JSON.parse(raw('expected.json').toString('utf8')) as Expected
const STORE = decodeText(buf('store.json')).text

describe('JSON parsing mirrors the backend', () => {
  it.each(Object.keys(expected))('%s: same nodes, kinds, paths and code-point spans', (name) => {
    const doc = parseJson(decodeText(buf(name)).text, name.endsWith('.jsonl'))
    const got = doc.nodes.map((n, i) => [pathOf(doc, i), n.kind, doc.toCodePoint(n.start), doc.toCodePoint(n.end), n.parent, n.key])
    expect(doc.syntax).toBe(expected[name].syntax)
    expect(got).toEqual(expected[name].nodes)
  })

  it('rejects what the backend rejects', () => {
    for (const bad of ['{"a": 1,, "b": 2}', '[1 2]', '{"a": 01}', 'NaN', "{'a': 1}", '["open]', '{"a": 1}{}', '{"t": "a\tb"}']) {
      expect(() => parseJson(bad, false), bad).toThrow()
    }
    expect(() => parseJson('[1, 2,]\n', true)).toThrow()
    expect(() => parseJson('{"a":\n1}\n', true)).toThrow()
  })

  it('writes path steps like the backend', () => {
    expect([step('name'), step('two words'), step("it's"), step('')]).toEqual(['.name', "['two words']", "['it\\'s']", "['']"])
  })

  it('maps UTF-16 indices back to code points', () => {
    const at = codePointOffset('a😀b')
    expect([at(0), at(1), at(3), at(4)]).toEqual([0, 1, 2, 3])
  })
})

/** A backend-style region for the first occurrence of `needle` in the store file (code points = UTF-16 here). */
const regionOf = (needle: string, keys: string[] = []): JsonRegion => {
  const s = STORE.indexOf(needle)
  return { path: '$', char_start: s, char_end: s + needle.length, line_start: 1, line_end: 1, keys }
}
const productLine = (k: number) => STORE.split('\n').findIndex((l) => l.includes(`"sku": "KO-${1000 + k * 3}"`))

describe('resolving backend regions', () => {
  const doc = parseJson(STORE, false)

  it('finds one value by its exact span', () => {
    const [n] = resolveRegion(doc, regionOf('"10:00-16:00"'))
    expect(pathOf(doc, n)).toBe('$.store.opening_hours.saturday')
  })

  it('finds whole elements and only the named members of a run', () => {
    const lines = STORE.split('\n')
    const start = lines.slice(0, productLine(2)).join('\n').length + 1 + 4
    const end = lines.slice(0, productLine(4) + 1).join('\n').length - 1 // before the line's trailing comma
    const run = { path: '$.products[2:5]', char_start: start, char_end: end, line_start: 1, line_end: 1 }
    expect(resolveRegion(doc, run).map((n) => pathOf(doc, n))).toEqual(['$.products[2]', '$.products[3]', '$.products[4]'])
    expect(resolveRegion(doc, { ...run, keys: ['price'] }).map((n) => pathOf(doc, n))).toEqual([
      '$.products[2].price',
      '$.products[3].price',
      '$.products[4].price',
    ])
    const one = { ...run, char_end: lines.slice(0, productLine(2) + 1).join('\n').length - 1 }
    expect(resolveRegion(doc, { ...one, keys: ['sku', 'stock'] }).map((n) => pathOf(doc, n))).toEqual(['$.products[2].sku', '$.products[2].stock'])
  })

  it('opens the root and small containers, keeps long arrays and records collapsed, finds hidden values', () => {
    const open = initialExpanded(doc)
    const rows = visibleRows(doc, open).map((n) => pathOf(doc, n))
    expect(rows).toContain('$.store.opening_hours')
    expect(rows).toContain('$.staff[0]')
    expect(rows).toContain('$.products')
    expect(rows).not.toContain('$.products[0]') // 60 items: collapsed
    expect(findNodes(doc, 'kestrel').map((n) => pathOf(doc, n))).toEqual(['$.store.name'])
    expect(preview(doc, doc.nodes[0].children[0])).toBe('name, address, opening_hours')
    expect(rows).toContain('$.store.opening_hours.saturday')
    expect(rows).not.toContain('$.staff[0].name') // elements show a preview
    const lines = parseJson(decodeText(buf('records.jsonl')).text, true)
    expect(initialExpanded(lines)).toEqual(new Set([0]))
    expect(nodeTextRegion(lines, lines.nodes[0].children[1])).toMatchObject({ line_start: 3, line_end: 3 })
  })
})

let scroll: number
beforeEach(() => {
  scroll = 0
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(600)
  Object.defineProperty(HTMLElement.prototype, 'scrollTop', { configurable: true, get: () => scroll, set: (v: number) => (scroll = v) })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, arrayBuffer: async () => buf('store.json'), json: async () => [] })))
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  delete (HTMLElement.prototype as Partial<HTMLElement>).scrollTop
  localStorage.clear()
  document.body.replaceChildren()
})

const rowFor = (c: HTMLElement, doc: ReturnType<typeof parseJson>, path: string) => {
  const i = doc.nodes.findIndex((_, k) => pathOf(doc, k) === path)
  return c.querySelector<HTMLElement>(`[data-node="${i}"]`)
}
const price: JsonLocation = { kind: 'json', nodes: 1, regions: [{ ...regionOf('"10:00-16:00"'), path: '$.store.opening_hours.saturday' }] }

describe('JsonViewer', () => {
  const doc = parseJson(STORE, false)

  it('is registered for JSON and JSON Lines', () => {
    expect(adapters.json).toBeTruthy()
    expect(adapters.jsonl).toBe(adapters.json)
  })

  it('shows a readable tree: names, types, sizes, tables, and the selected value in the bar', async () => {
    const onState = vi.fn()
    const { container } = render(<JsonViewer src="/f" format="json" ref={createRef<ViewerHandle>()} onState={onState} />)
    await waitFor(() => expect(onState).toHaveBeenCalledWith(expect.objectContaining({ status: 'ready', mode: 'tree' })))
    expect(screen.getByRole('tree')).toBeInTheDocument()
    const hours = rowFor(container, doc, '$.store.opening_hours.saturday')!
    expect(hours).toHaveTextContent('saturday:"10:00-16:00"')
    expect(hours.querySelector('.ad-jt-no')).toHaveTextContent('8') // the file's line
    const products = rowFor(container, doc, '$.products')!
    expect(products).toHaveTextContent('60 records')
    expect(products).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByText('JSONC')).toHaveAttribute('title', expect.stringContaining('comments'))
    fireEvent.click(rowFor(container, doc, '$.settings.tax_rate')!)
    expect(screen.getByLabelText('Selected value')).toHaveTextContent('$.settings.tax_ratenumber0.19')
    fireEvent.click(products.querySelector('button')!)
    expect(rowFor(container, doc, '$.products[0]')).not.toBeNull()
  })

  it('a citation opens its branch, washes the exact rows and pins the note', async () => {
    const ref = createRef<ViewerHandle>()
    const onState = vi.fn()
    const { container } = render(<JsonViewer src="/f" format="json" ref={ref} onState={onState} />)
    await waitFor(() => expect(onState).toHaveBeenCalledWith(expect.objectContaining({ status: 'ready' })))
    const lines = STORE.split('\n')
    const start = lines.slice(0, productLine(40)).join('\n').length + 5
    const end = lines.slice(0, productLine(41) + 1).join('\n').length - 1
    const run: JsonLocation = { kind: 'json', nodes: 2, regions: [{ path: '$.products[40:42].stock', char_start: start, char_end: end, line_start: 1, line_end: 1, keys: ['stock'] }] }
    act(() => ref.current!.highlight([{ location: run, label: '2' }]))
    act(() => ref.current!.navigateTo(run))
    const stock = rowFor(container, doc, '$.products[40].stock')!
    expect(stock).toHaveAttribute('data-hit', 'evidence')
    expect(stock.querySelector('.ad-pin')).toHaveTextContent('2')
    expect(rowFor(container, doc, '$.products[41].stock')).toHaveAttribute('data-hit', 'evidence')
    expect(rowFor(container, doc, '$.products[40].sku')).not.toHaveAttribute('data-hit')
    expect(scroll).toBeGreaterThan(0)
    act(() => ref.current!.clearHighlights())
    expect(container.querySelector('[data-hit]')).toBeNull()
  })

  it('finds values inside collapsed arrays and opens them', async () => {
    const ref = createRef<ViewerHandle>()
    const onState = vi.fn()
    const { container } = render(<JsonViewer src="/f" format="json" ref={ref} onState={onState} />)
    await waitFor(() => expect(onState).toHaveBeenCalledWith(expect.objectContaining({ status: 'ready' })))
    act(() => ref.current!.search('KO-1150'))
    const hit = rowFor(container, doc, '$.products[50].sku')!
    expect(hit).toHaveAttribute('data-find', 'current')
    expect(hit).toHaveAttribute('aria-selected', 'true')
  })

  it('switches to Raw and keeps the evidence, as exact text marks', async () => {
    const ref = createRef<ViewerHandle>()
    const onState = vi.fn()
    const { container } = render(<JsonViewer src="/f" format="json" ref={ref} onState={onState} />)
    await waitFor(() => expect(onState).toHaveBeenCalledWith(expect.objectContaining({ status: 'ready', mode: 'tree' })))
    act(() => ref.current!.highlight([{ location: price, label: '1' }]))
    act(() => ref.current!.setMode!('raw'))
    await waitFor(() => expect(container.querySelector('mark[data-kinds="evidence"]')).toHaveTextContent('"10:00-16:00"'))
    expect(onState).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'ready', mode: 'raw' }))
    expect(container.querySelector('[data-line="2"]')).toHaveTextContent('// Exported by the shop system') // comments shown
    expect(localStorage.getItem('everydoc.jsonView')).toBe('raw')
  })
})

describe('citation click-through (JSON)', () => {
  it('activating a citation washes its value in the tree', async () => {
    const doc: DocumentOut = {
      id: 'd7', title: 'store', filename: 'store.json', format: 'json', size_bytes: STORE.length, page_count: null, extent: '83 lines',
      version: 1, status: 'ready', progress: 1, stage_detail: null, error: null, file_url: '/api/documents/d7/file', created_at: '2026-11-29T00:00:00Z',
    }  // prettier-ignore
    const citation: Citation = { block_id: 'json:3:0:aa', quote: '"10:00-16:00"', page: null, ref: '$.store.opening_hours.saturday', location: price, match: 'exact', score: 100, flags: [] }
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <DocumentViewer doc={doc} />
      </QueryClientProvider>,
    )
    await screen.findByRole('tree')
    act(() => useUi.getState().activate('m1:1', 1, citation))
    await waitFor(() => expect(container.querySelector('[data-hit="evidence"]')).not.toBeNull())
    expect(container.querySelector('[data-hit="evidence"]')).toHaveTextContent('saturday')
  })
})
