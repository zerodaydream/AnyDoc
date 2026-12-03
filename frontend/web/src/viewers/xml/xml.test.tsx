import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Citation, DocumentOut, XmlLocation, XmlRegion } from '../../lib/api'
import { useUi } from '../../stores/ui'
import type { ViewerHandle } from '../core/contract'
import { DocumentViewer } from '../core/DocumentViewer'
import { adapters } from '../core/registry'
import { decodeText } from '../text/text'
import { findNodes, initialExpanded, parseXml, pathOf, preview, proseShare, readingBlocks, resolveRegion, tableOf, textContent, visibleRows } from './xml'
import XmlViewer from './XmlViewer'

// Written by `uv run python -m backend.tests.xmlgen`: edge files + the backend parser's nodes for each.
const FIXTURES = resolve(__dirname, 'fixtures')
const raw = (name: string) => readFileSync(resolve(FIXTURES, name))
const buf = (name: string) => {
  const b = raw(name)
  return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength) as ArrayBuffer
}
type Expected = Record<
  string,
  {
    prose_share: number
    nodes: [string, string, number, number, number, string | null, string][]
    texts: Record<string, string>
  }
>
const expected = JSON.parse(raw('expected.json').toString('utf8')) as Expected
const CATALOGUE = decodeText(buf('catalogue.xml')).text
const ARTICLE = decodeText(buf('article.xml')).text

describe('XML parsing mirrors the backend', () => {
  it.each(Object.keys(expected))('%s: same nodes, paths, code-point spans, texts and prose share', (name) => {
    const doc = parseXml(decodeText(buf(name)).text)
    const got = doc.nodes.map((n, i) => [pathOf(doc, i), n.kind, doc.toCodePoint(n.start), doc.toCodePoint(n.end), n.parent, n.name, n.value])
    expect(got).toEqual(expected[name].nodes)
    const texts = Object.fromEntries(doc.nodes.flatMap((n, i) => (n.kind === 'element' ? [[pathOf(doc, i), textContent(doc, i)]] : [])))
    expect(texts).toEqual(expected[name].texts)
    expect(proseShare(doc)).toBeCloseTo(expected[name].prose_share, 2)
  })

  it('rejects what the backend rejects, entity declarations included', () => {
    const bad = [
      '<a>', '<a></b>', '<a x=1/>', '<a x="1" x="2"/>', '<a>&nbsp;</a>', '<a>AT&T</a>', '<a>&#0;</a>', '<a x="<"/>', '<a/><b/>',
      'text', '<a><!-- open</a>', '<a><![CDATA[x</a>', '<a/>\n<?xml version="1.0"?>', "<a b='1'c='2'/>",
      '<!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><l>&b;</l>', '',
    ] // prettier-ignore
    for (const t of bad) expect(() => parseXml(t), t).toThrow()
  })
})

/** A backend-style region for the first occurrence of `needle` in a file (code points = UTF-16 here). */
const regionOf = (text: string, needle: string, keys: string[] = []): XmlRegion => {
  const s = text.indexOf(needle)
  return {
    path: '/',
    char_start: s,
    char_end: s + needle.length,
    line_start: 1,
    line_end: 1,
    keys,
  }
}
const seedLine = (k: number) => CATALOGUE.split('\n').findIndex((l) => l.includes(`sku="WS-${200 + k * 7}"`))
const lineSpan = (from: number, to: number) => {
  const lines = CATALOGUE.split('\n')
  const start = lines.slice(0, from).join('\n').length + 1 + 4 // after the indent
  const end = lines.slice(0, to + 1).join('\n').length
  return { start, end }
}

describe('resolving backend regions and reading the tree', () => {
  const doc = parseXml(CATALOGUE)

  it('finds an attribute and an element by exact span', () => {
    const [a] = resolveRegion(doc, regionOf(CATALOGUE, 'vat_rate="0.07"'))
    expect(pathOf(doc, a)).toBe('/catalogue/shop/@vat_rate')
    const [e] = resolveRegion(doc, regionOf(CATALOGUE, '<town>Brackenmoor</town>'))
    expect(pathOf(doc, e)).toBe('/catalogue/contact/town')
  })

  it('finds a run of records, and only the named children or attributes of each', () => {
    const { start, end } = lineSpan(seedLine(2), seedLine(4))
    const run = {
      path: '/catalogue/seeds/seed[position()>=3 and position()<=5]',
      char_start: start,
      char_end: end,
      line_start: 1,
      line_end: 1,
    }
    expect(resolveRegion(doc, run).map((n) => pathOf(doc, n))).toEqual(['/catalogue/seeds/seed[3]', '/catalogue/seeds/seed[4]', '/catalogue/seeds/seed[5]'])
    expect(resolveRegion(doc, { ...run, keys: ['@sku', 'stock'] }).map((n) => pathOf(doc, n))).toEqual([
      '/catalogue/seeds/seed[3]/@sku',
      '/catalogue/seeds/seed[3]/stock',
      '/catalogue/seeds/seed[4]/@sku',
      '/catalogue/seeds/seed[4]/stock',
      '/catalogue/seeds/seed[5]/@sku',
      '/catalogue/seeds/seed[5]/stock',
    ])
  })

  it('opens small branches, keeps records collapsed with previews, marks tables, finds hidden values', () => {
    const rows = visibleRows(doc, initialExpanded(doc)).map((n) => pathOf(doc, n))
    expect(rows).toContain('/catalogue/contact/town')
    expect(rows).toContain('/catalogue/seeds')
    expect(rows).not.toContain('/catalogue/seeds/seed[1]') // 48 records: collapsed
    const seeds = doc.nodes.findIndex((_, i) => pathOf(doc, i) === '/catalogue/seeds')
    expect(tableOf(doc, seeds)).toEqual(['seed', 48])
    expect(preview(doc, doc.nodes[seeds].children[0])).toBe('name: Purple Kale, category: Vegetables, price: 2, stock: 0')
    expect(findNodes(doc, 'brackenmoor').map((n) => pathOf(doc, n))).toEqual(['/catalogue/contact/town'])
    expect(findNodes(doc, 'WS-319').map((n) => pathOf(doc, n))).toEqual(['/catalogue/seeds/seed[18]'])
  })

  it('reads a prose document as headings, paragraphs and fields', () => {
    const art = parseXml(ARTICLE)
    const blocks = readingBlocks(art).map((b) => [b.kind, b.level, textContent(art, b.node).slice(0, 24)])
    expect(blocks).toEqual([
      ['heading', 1, 'Saving Seed from Open-Po'],
      ['heading', 2, 'Why save seed'],
      ['para', 2, 'Saving seed lets a garde'],
      ['para', 2, 'It also keeps varieties '],
      ['heading', 2, 'How to start'],
      ['para', 2, 'Begin with self-pollinat'],
      ['para', 2, 'Let the pods dry on the '],
    ])
    expect(proseShare(art)).toBeGreaterThanOrEqual(0.5)
    expect(proseShare(doc)).toBeLessThan(0.5)
  })
})

let scroll: number
let file = 'catalogue.xml'
beforeEach(() => {
  scroll = 0
  file = 'catalogue.xml'
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(600)
  Object.defineProperty(HTMLElement.prototype, 'scrollTop', {
    configurable: true,
    get: () => scroll,
    set: (v: number) => (scroll = v),
  })
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  )
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      observe() {}
      disconnect() {}
    },
  )
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({
      ok: true,
      status: 200,
      arrayBuffer: async () => buf(file),
      json: async () => [],
    })),
  )
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  delete (HTMLElement.prototype as Partial<HTMLElement>).scrollTop
  localStorage.clear()
  document.body.replaceChildren()
})

const rowFor = (c: HTMLElement, doc: ReturnType<typeof parseXml>, path: string) => {
  const i = doc.nodes.findIndex((_, k) => pathOf(doc, k) === path)
  return c.querySelector<HTMLElement>(`[data-node="${i}"]`)
}
const vat: XmlLocation = {
  kind: 'xml',
  nodes: 1,
  regions: [
    {
      ...regionOf(CATALOGUE, 'vat_rate="0.07"'),
      path: '/catalogue/shop/@vat_rate',
    },
  ],
}

async function mount(ref = createRef<ViewerHandle>()) {
  const onState = vi.fn()
  const view = render(<XmlViewer src="/f" format="xml" ref={ref} onState={onState} />)
  await waitFor(() => expect(onState).toHaveBeenCalledWith(expect.objectContaining({ status: 'ready' })))
  return { ...view, onState, ref }
}

describe('XmlViewer', () => {
  const doc = parseXml(CATALOGUE)

  it('is registered for XML', () => {
    expect(adapters.xml).toBeTruthy()
  })

  it('opens data as a tree: tags, inline attributes, text values, tables, and the selected node in the bar', async () => {
    const { container, onState } = await mount()
    expect(onState).toHaveBeenLastCalledWith(
      expect.objectContaining({
        mode: 'tree',
        modes: expect.arrayContaining([expect.objectContaining({ id: 'reading' })]),
      }),
    )
    const town = rowFor(container, doc, '/catalogue/contact/town')!
    expect(town).toHaveTextContent('<town>Brackenmoor')
    expect(town.querySelector('.ad-jt-no')).toHaveTextContent('7')
    const shop = rowFor(container, doc, '/catalogue/shop')!
    expect(shop).toHaveTextContent('<shop name="Wrenfield Seed Co." currency="EUR" vat_rate="0.07" min_order="15"/>')
    const seeds = rowFor(container, doc, '/catalogue/seeds')!
    expect(seeds).toHaveTextContent('48 records')
    expect(seeds).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(screen.getByTitle('@vat_rate'))
    expect(screen.getByLabelText('Selected node')).toHaveTextContent('/catalogue/shop/@vat_rateattribute0.07')
    fireEvent.click(seeds.querySelector('button')!)
    expect(rowFor(container, doc, '/catalogue/seeds/seed[1]')).not.toBeNull()
  })

  it('a citation opens its branch, washes the exact nodes and pins the note', async () => {
    const { container, ref } = await mount()
    const { start, end } = lineSpan(seedLine(40), seedLine(41))
    const run: XmlLocation = {
      kind: 'xml',
      nodes: 2,
      regions: [
        {
          path: '/catalogue/seeds/seed[position()>=41 and position()<=42]/stock',
          char_start: start,
          char_end: end,
          line_start: 1,
          line_end: 1,
          keys: ['stock'],
        },
      ],
    }
    act(() => ref.current!.highlight([{ location: run, label: '2' }]))
    act(() => ref.current!.navigateTo(run))
    const stock = rowFor(container, doc, '/catalogue/seeds/seed[41]/stock')!
    expect(stock).toHaveAttribute('data-hit', 'evidence')
    expect(stock.querySelector('.ad-pin')).toHaveTextContent('2')
    expect(rowFor(container, doc, '/catalogue/seeds/seed[42]/stock')).toHaveAttribute('data-hit', 'evidence')
    expect(rowFor(container, doc, '/catalogue/seeds/seed[41]/name')).not.toHaveAttribute('data-hit')
    expect(scroll).toBeGreaterThan(0)
    act(() => ref.current!.highlight([{ location: vat, label: '1' }]))
    expect(container.querySelector('.ad-xt-attr[data-hit="evidence"]')).toHaveTextContent('vat_rate="0.07"')
    act(() => ref.current!.clearHighlights())
    expect(container.querySelector('[data-hit]')).toBeNull()
  })

  it('finds values inside collapsed records and opens them', async () => {
    const { container, ref } = await mount()
    act(() => ref.current!.search('WS-319'))
    const hit = rowFor(container, doc, '/catalogue/seeds/seed[18]')!
    expect(hit).toHaveAttribute('data-find', 'current')
    expect(hit).toHaveAttribute('aria-selected', 'true')
  })

  it('opens prose in Reading view with formatting, and washes cited paragraphs', async () => {
    file = 'article.xml'
    const art = parseXml(ARTICLE)
    const { container, onState, ref } = await mount()
    expect(onState).toHaveBeenLastCalledWith(expect.objectContaining({ mode: 'reading' }))
    expect(screen.getByRole('heading', { name: 'Why save seed' })).toBeInTheDocument()
    expect(container.querySelector('em')).toHaveTextContent('adapt')
    const para = art.nodes.findIndex((_, i) => pathOf(art, i) === '/article/section[2]/para')
    const n = art.nodes[para]
    const loc: XmlLocation = {
      kind: 'xml',
      nodes: 1,
      regions: [
        {
          path: '/article/section[2]/para',
          char_start: n.start,
          char_end: n.end,
          line_start: 1,
          line_end: 1,
        },
      ],
    }
    act(() => ref.current!.highlight([{ location: loc, label: '1' }]))
    const hit = container.querySelector('.ad-md-hit')!
    expect(hit).toHaveTextContent('Begin with self-pollinating crops')
    expect(hit.querySelector('.ad-pin')).toHaveTextContent('1')
    fireEvent.click(hit)
    expect(screen.getByLabelText('Selected node')).toHaveTextContent('/article/section[2]/para')
    act(() => ref.current!.search('pods'))
    expect(container.querySelector('[data-find="current"]')).toHaveTextContent('Let the pods dry')
    act(() => ref.current!.setMode!('tree'))
    await waitFor(() => expect(screen.getByRole('tree')).toBeInTheDocument())
    expect(rowFor(container, art, '/article/section[2]/para')).toHaveAttribute('data-hit', 'evidence')
  })

  it('switches to Raw, keeps the evidence as exact text marks, and remembers Raw', async () => {
    const { container, onState, ref } = await mount()
    act(() => ref.current!.highlight([{ location: vat, label: '1' }]))
    act(() => ref.current!.setMode!('raw'))
    await waitFor(() => expect(container.querySelector('mark[data-kinds="evidence"]')).toHaveTextContent('vat_rate="0.07"'))
    expect(onState).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'ready', mode: 'raw' }))
    expect(container.querySelector('[data-line="2"]')).toHaveTextContent('<!-- Exported by the Wrenfield shop system. -->')
    expect(localStorage.getItem('everydoc.xmlRaw')).toBe('1')
  })
})

describe('citation click-through (XML)', () => {
  it('activating a citation washes its node in the tree', async () => {
    const doc: DocumentOut = {
      id: 'd8', title: 'catalogue', filename: 'catalogue.xml', format: 'xml', size_bytes: CATALOGUE.length, page_count: null, extent: '71 lines',
      version: 1, status: 'ready', progress: 1, stage_detail: null, error: null, file_url: '/api/documents/d8/file', created_at: '2026-11-30T00:00:00Z',
    } // prettier-ignore
    const citation: Citation = {
      block_id: 'xml:4:0:aa',
      quote: '"0.07"',
      page: null,
      ref: '/catalogue/shop/@vat_rate',
      location: vat,
      match: 'exact',
      score: 100,
      flags: [],
    }
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <DocumentViewer doc={doc} />
      </QueryClientProvider>,
    )
    await screen.findByRole('tree')
    act(() => useUi.getState().activate('m1:1', 1, citation))
    await waitFor(() => expect(container.querySelector('[data-hit="evidence"]')).not.toBeNull())
    expect(container.querySelector('[data-hit="evidence"]')).toHaveTextContent('vat_rate')
  })
})
