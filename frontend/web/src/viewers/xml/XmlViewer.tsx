import { Fragment, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { ChevronRight, ChevronsDownUp, ChevronsUpDown, Table2 } from 'lucide-react'
import { Tooltip } from '../../components/ui/Tooltip'
import type { SourceLocation, TextLocation } from '../../lib/api'
import type { Highlight, ViewerHandle, ViewerMode, ViewerProps, ViewerState } from '../core/contract'
import { decodeText } from '../text/text'
import TextViewer from '../text/TextViewer'
import { useUiScale } from '../core/useUiScale'
import {
  ancestors,
  attrsOf,
  contentOf,
  findNodes,
  gapSpace,
  initialExpanded,
  inlineStyle,
  isMixed,
  isTextLeaf,
  lineAt,
  nodeTextRegion,
  parseXml,
  pathOf,
  preview,
  proseShare,
  readingBlocks,
  resolveRegion,
  rowChildren,
  rowOf,
  sizeLabel,
  tableOf,
  textContent,
  visibleRows,
  type ReadingBlock,
  type XDoc,
} from './xml'
import '../text/prose.css'
import '../json/json.css'
import './xml.css'

const ROW = 26 // px at 100%
const INDENT = 18
const OVERSCAN = 12
const MODES: ViewerMode[] = [
  { id: 'tree', label: 'Tree' },
  { id: 'reading', label: 'Reading' },
  { id: 'raw', label: 'Raw' },
]
const RAW_KEY = 'everydoc.xmlRaw' // only a chosen Raw view is remembered; Tree vs Reading follows the file
const PROSE = 0.5
type Mode = 'tree' | 'reading' | 'raw'
const TYPE: Record<string, string> = {
  element: 'element',
  attribute: 'attribute',
  text: 'text',
}

const xmlRegions = (l: SourceLocation) => (l.kind === 'xml' ? l.regions : [])

/** A citation's nodes: every region resolved by span against this file's own tree. */
function evidenceNodes(doc: XDoc, location: SourceLocation): number[][] {
  return xmlRegions(location).map((r) => resolveRegion(doc, r))
}

const overlaps = (doc: XDoc, a: number, b: number) => doc.nodes[a].start < doc.nodes[b].end && doc.nodes[b].start < doc.nodes[a].end

/**
 * An XML file three ways. Tree: elements with their attributes inline, text values, sizes and previews, repeated
 * records marked as tables, line numbers. Reading: the document's headings and paragraphs as formatted text, for
 * prose-heavy files (opened by default when most of the text is prose). Raw: the file text. The bar shows the
 * selected node's XPath, type and full value. Citations open the branches they name, wash the exact nodes, pin the
 * note, and work in all three views.
 */
export default function XmlViewer({ src, ref, onState }: ViewerProps) {
  const box = useRef<HTMLDivElement>(null)
  const page = useRef<HTMLDivElement>(null)
  const raw = useRef<ViewerHandle>(null)
  const [doc, setDoc] = useState<XDoc | null>(null)
  const [broken, setBroken] = useState(false) // the browser couldn't build the tree: raw view only
  const [mode, setModeState] = useState<Mode>('tree')
  const [expanded, setExpanded] = useState<Set<number>>(new Set())
  const [selected, setSelected] = useState<number | null>(null)
  const [hl, setHl] = useState<Highlight[]>([])
  const [find, setFind] = useState<{
    query: string
    hits: number[]
    i: number
  } | null>(null)
  const [zoom, setScale] = useState(1) // the reader's zoom; drawn at zoom x the fluid UI scale
  const scale = zoom * useUiScale()
  const [view, setView] = useState({ top: 0, height: 600 })
  const [target, setTarget] = useState<{
    node: number
    center: boolean
  } | null>(null)
  const [rawReady, setRawReady] = useState(false)
  const onStateRef = useRef(onState)
  useEffect(() => {
    onStateRef.current = onState
  })
  const structured = !broken && !!doc && mode !== 'raw'

  useEffect(() => {
    const ctl = new AbortController()
    onStateRef.current({ status: 'loading' })
    fetch(src, { signal: ctl.signal })
      .then((r) => {
        if (!r.ok) throw new Error(`The file could not be loaded (${r.status}).`)
        return r.arrayBuffer()
      })
      .then((buf) => {
        const { text } = decodeText(buf)
        try {
          const d = parseXml(text)
          setDoc(d)
          setExpanded(initialExpanded(d))
          setModeState(localStorage.getItem(RAW_KEY) === '1' ? 'raw' : proseShare(d) >= PROSE ? 'reading' : 'tree')
        } catch {
          setBroken(true)
        }
      })
      .catch((err: Error) => {
        if (!ctl.signal.aborted)
          onStateRef.current({
            status: 'error',
            message: err.message || 'The file could not be displayed.',
          })
      })
    return () => ctl.abort()
  }, [src])

  useEffect(() => {
    if (structured) onStateRef.current({ status: 'ready', scale: zoom, modes: MODES, mode })
  }, [structured, zoom, mode])

  useEffect(() => {
    const el = box.current
    if (!el || !structured || mode !== 'tree') return
    const measure = () => setView((v) => ({ ...v, height: el.clientHeight || 600 }))
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [structured, mode])

  const rows = useMemo(() => (doc ? visibleRows(doc, expanded) : []), [doc, expanded])
  const rowIndex = useMemo(() => new Map(rows.map((n, k) => [n, k])), [rows])
  const blocks = useMemo(() => (doc ? readingBlocks(doc) : []), [doc])

  // Evidence: resolved nodes per citation; rows that show them; one pin per citation on its first row.
  const evidence = useMemo(() => {
    const nodes = new Set<number>()
    const low = new Set<number>()
    const rowsHit = new Map<number, 'evidence' | 'low'>()
    const pins = new Map<number, { label: string; low: boolean }>()
    const flat: { node: number; low: boolean }[] = []
    if (!doc) return { nodes, low, rowsHit, pins, flat }
    for (const h of hl) {
      const found = evidenceNodes(doc, h.location).flat()
      for (const n of found) {
        ;(h.lowConfidence ? low : nodes).add(n)
        const r = rowOf(doc, n)
        if (rowsHit.get(r) !== 'evidence') rowsHit.set(r, h.lowConfidence ? 'low' : 'evidence')
        flat.push({ node: n, low: !!h.lowConfidence })
      }
      if (found.length && h.label) {
        const r = rowOf(doc, found[0])
        if (!pins.has(r)) pins.set(r, { label: h.label, low: !!h.lowConfidence })
      }
    }
    return { nodes, low, rowsHit, pins, flat }
  }, [doc, hl])

  /** A row is washed when it, a node it shows, or an element around it is evidence. */
  const hitOf = (i: number): 'evidence' | 'low' | undefined => {
    if (!doc) return undefined
    for (let n = i; n >= 0; n = doc.nodes[n].parent) {
      const h = evidence.rowsHit.get(n)
      if (h && (n === i || evidence.nodes.has(n) || evidence.low.has(n))) return h
    }
    return undefined
  }

  /** Reading blocks that overlap evidence, and the first block of each citation for its pin. */
  const readingHits = useMemo(() => {
    const hits = new Map<number, 'evidence' | 'low'>()
    const pins = new Map<number, { label: string; low: boolean }>()
    if (!doc) return { hits, pins }
    blocks.forEach((b, k) => {
      for (const e of evidence.flat) {
        if (!overlaps(doc, b.node, e.node)) continue
        if (hits.get(k) !== 'evidence') hits.set(k, e.low ? 'low' : 'evidence')
        if (!e.low) break
      }
    })
    for (const h of hl) {
      const found = evidenceNodes(doc, h.location).flat()
      const k = blocks.findIndex((b) => found.some((n) => overlaps(doc, b.node, n)))
      if (k >= 0 && h.label && !pins.has(k)) pins.set(k, { label: h.label, low: !!h.lowConfidence })
    }
    return { hits, pins }
  }, [doc, blocks, evidence, hl])

  const blockOf = (node: number) => (doc ? blocks.findIndex((b) => overlaps(doc, b.node, node)) : -1)

  const reveal = (nodes: number[], focus?: number) => {
    if (!doc || !nodes.length) return
    setExpanded((prev) => {
      const next = new Set(prev)
      for (const n of nodes.slice(0, 500)) for (const a of ancestors(doc, rowOf(doc, n))) next.add(a)
      return next
    })
    setTarget({ node: rowOf(doc, focus ?? nodes[0]), center: true })
  }

  // Tree: citations and finds place their row ~30% down; keys only keep it in view. Reading: the block, ~30% down.
  useLayoutEffect(() => {
    if (!target || !doc) return
    if (mode === 'reading') {
      const k = blockOf(target.node)
      const el = page.current?.querySelector<HTMLElement>(`[data-block="${k}"]`)
      const scroller = box.current
      if (el && scroller) scroller.scrollTop = Math.max(0, el.offsetTop - scroller.clientHeight * 0.3)
      return
    }
    const el = box.current
    const k = rowIndex.get(target.node)
    if (!el || k === undefined) return
    const rowPx = ROW * scale
    const top = k * rowPx
    if (target.center || top < el.scrollTop || top + rowPx > el.scrollTop + el.clientHeight) {
      el.scrollTop = Math.max(0, top - el.clientHeight * 0.3)
      setView((v) => ({ ...v, top: el.scrollTop }))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- place only when asked to
  }, [target, rowIndex, mode])

  /** Backend location -> text location for the raw view: the exact spans of the nodes it names. */
  const asText = (location: SourceLocation): TextLocation => {
    if (!doc)
      return {
        kind: 'text',
        regions: xmlRegions(location).map(({ char_start, char_end, line_start, line_end }) => ({
          char_start,
          char_end,
          line_start,
          line_end,
        })),
      }
    return {
      kind: 'text',
      regions: evidenceNodes(doc, location)
        .flat()
        .map((n) => nodeTextRegion(doc, n)),
    }
  }

  useEffect(() => {
    if (mode !== 'raw' && !broken) return
    if (rawReady) raw.current?.highlight(hl.map((h) => ({ ...h, location: asText(h.location) })))
    // eslint-disable-next-line react-hooks/exhaustive-deps -- asText depends on doc, already covered by hl/doc
  }, [rawReady, hl, mode, broken, doc])

  const rawState = (s: ViewerState) => {
    setRawReady(s.status === 'ready')
    onStateRef.current(broken ? s : { ...s, modes: MODES, mode: 'raw' })
  }

  useImperativeHandle(ref, () => ({
    navigateTo(location: SourceLocation, regionIndex = 0) {
      if (!structured || !doc) {
        const regions = xmlRegions(location)
        const r = regions[regionIndex] ?? regions[0]
        if (!r) return
        const nodes = doc ? resolveRegion(doc, r) : []
        raw.current?.navigateTo({
          kind: 'text',
          regions: [nodes.length && doc ? nodeTextRegion(doc, nodes[0]) : r],
        })
        return
      }
      const per = evidenceNodes(doc, location)
      const nodes = per[regionIndex] ?? per[0] ?? []
      reveal(per.flat(), nodes[0])
    },
    highlight(hs: Highlight[]) {
      setHl(hs)
      if (doc) reveal(hs.flatMap((h) => evidenceNodes(doc, h.location).flat()))
    },
    clearHighlights() {
      setHl([])
      raw.current?.clearHighlights()
    },
    search(query: string, previous = false) {
      if (!structured || !doc) return raw.current?.search(query, previous)
      const all = find?.query === query ? find.hits : mode === 'reading' ? findBlocks(doc, blocks, query) : findNodes(doc, query)
      if (!all.length) return setFind({ query, hits: all, i: -1 })
      const i = find?.query === query ? (find.i + (previous ? -1 : 1) + all.length) % all.length : previous ? all.length - 1 : 0
      setFind({ query, hits: all, i })
      if (mode === 'reading') setTarget({ node: blocks[all[i]].node, center: true })
      else {
        setSelected(all[i])
        reveal([all[i]])
      }
    },
    goToPage() {},
    setMode(id: string) {
      if (id !== 'tree' && id !== 'raw' && id !== 'reading') return
      if (id === 'raw') localStorage.setItem(RAW_KEY, '1')
      else localStorage.removeItem(RAW_KEY)
      setRawReady(false)
      setFind(null)
      setModeState(id)
      if (id !== 'raw' && doc) {
        const first = hl.flatMap((h) => evidenceNodes(doc, h.location).flat())
        if (first.length) reveal(first)
      }
    },
    zoom(action) {
      if (!structured) return raw.current?.zoom(action)
      setScale((s) => (action === 'in' ? Math.min(2, s * 1.1) : action === 'out' ? Math.max(0.7, s / 1.1) : 1))
    },
  }))

  if (broken || (mode === 'raw' && doc)) return <TextViewer key="raw" src={src} format="text" ref={raw} onState={rawState} />
  if (!doc) return <div className="ad-viewer absolute inset-0" />

  const toggle = (i: number) =>
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(i)) next.delete(i)
      else next.add(i)
      return next
    })
  const findSet = new Set(find?.hits ?? [])
  const current = find && find.i >= 0 ? find.hits[find.i] : null
  const sel = selected !== null ? doc.nodes[selected] : null
  const syntaxTip = `XML${doc.doctype ? ' with a DOCTYPE' : ''}${doc.comments ? `, ${doc.comments.toLocaleString('en')} comment${doc.comments === 1 ? '' : 's'}` : ''}. Comments and the DOCTYPE are shown in Raw view and are not data.`

  const bar = (
    <div className="ad-json-bar" aria-label="Selected node">
      {sel && selected !== null ? (
        <>
          <span className="ad-json-path" title={pathOf(doc, selected)}>
            <bdi dir="ltr">{pathOf(doc, selected)}</bdi>
          </span>
          <span className="ad-json-type">{TYPE[sel.kind]}</span>
          <span className="ad-json-value" title={sel.kind === 'element' ? undefined : sel.value}>
            {selectedValue(doc, selected)}
          </span>
        </>
      ) : (
        <span className="ad-json-hint">{mode === 'reading' ? 'Click a paragraph to see where it is in the XML' : 'Select a node to see its path, type and full text'}</span>
      )}
      <span className="ad-json-syntax" title={syntaxTip}>
        XML
      </span>
      {mode === 'tree' && (
        <>
          <Tooltip content="Expand all" className="contents">
            <button
              type="button"
              className="ad-json-tool"
              aria-label="Expand all"
              onClick={() => setExpanded(new Set(doc.nodes.flatMap((_, i) => (rowChildren(doc, i).length ? [i] : []))))}
            >
              <ChevronsUpDown size={14} />
            </button>
          </Tooltip>
          <Tooltip content="Collapse all" className="contents">
            <button type="button" className="ad-json-tool" aria-label="Collapse all" onClick={() => setExpanded(new Set([0]))}>
              <ChevronsDownUp size={14} />
            </button>
          </Tooltip>
        </>
      )}
    </div>
  )

  if (mode === 'reading')
    return (
      <div className="ad-json absolute inset-0 flex flex-col" style={{ ['--ad-scale' as string]: scale }}>
        {bar}
        <div ref={box} className="ad-viewer relative min-h-0 flex-1 overflow-auto">
          <div ref={page} className="ad-md ad-xr" aria-label="XML reading view">
            {blocks.map((b, k) => (
              <ReadingRow
                key={b.node}
                doc={doc}
                block={b}
                k={k}
                hit={readingHits.hits.get(k)}
                pin={readingHits.pins.get(k)}
                find={current === k ? 'current' : findSet.has(k) ? 'match' : undefined}
                onSelect={() => setSelected(b.node)}
              />
            ))}
            {!blocks.length && <p className="ad-xr-empty">This file has no text to read. Switch to Tree to see its structure.</p>}
          </div>
        </div>
      </div>
    )

  const rowPx = ROW * scale
  const first = Math.max(0, Math.floor(view.top / rowPx) - OVERSCAN)
  const last = Math.min(rows.length, Math.ceil((view.top + view.height) / rowPx) + OVERSCAN)
  const gutter = `${String(lineAt(doc, doc.text.length)).length + 1.5}ch`
  const selectedRow = selected !== null ? rowOf(doc, selected) : null

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const k = selectedRow !== null ? rowIndex.get(selectedRow) : undefined
    const move = (to: number) => {
      const node = rows[Math.min(rows.length - 1, Math.max(0, to))]
      if (node === undefined) return
      setSelected(node)
      setTarget({ node, center: false })
    }
    const open = selectedRow !== null && rowChildren(doc, selectedRow).length > 0
    if (e.key === 'ArrowDown') move(k === undefined ? 0 : k + 1)
    else if (e.key === 'ArrowUp') move(k === undefined ? 0 : k - 1)
    else if (selectedRow !== null && e.key === 'ArrowRight' && open) {
      if (!expanded.has(selectedRow)) toggle(selectedRow)
      else move((k ?? 0) + 1)
    } else if (selectedRow !== null && e.key === 'ArrowLeft') {
      const up = rowIndex.get(doc.nodes[selectedRow].parent)
      if (expanded.has(selectedRow)) toggle(selectedRow)
      else if (up !== undefined) move(up)
    } else if (selectedRow !== null && (e.key === 'Enter' || e.key === ' ') && open) toggle(selectedRow)
    else return
    e.preventDefault()
  }

  return (
    <div
      className="ad-json absolute inset-0 flex flex-col"
      style={{
        ['--ad-scale' as string]: scale,
        ['--ad-gutter' as string]: gutter,
      }}
    >
      {bar}
      <div
        ref={box}
        className="ad-viewer relative min-h-0 flex-1 overflow-auto"
        role="tree"
        aria-label="XML tree"
        tabIndex={0}
        onKeyDown={onKey}
        onScroll={(e) => {
          const top = e.currentTarget.scrollTop
          setView((v) => ({ ...v, top }))
        }}
      >
        <div className="ad-jt" style={{ height: rows.length * rowPx }}>
          {rows.slice(first, last).map((i, k) => {
            const n = doc.nodes[i]
            const kids = rowChildren(doc, i)
            const open = expanded.has(i)
            const pin = evidence.pins.get(i)
            return (
              <div
                key={i}
                role="treeitem"
                aria-level={n.depth + 1}
                aria-expanded={kids.length ? open : undefined}
                aria-selected={selectedRow === i}
                className="ad-jt-row"
                data-node={i}
                data-hit={hitOf(i)}
                data-find={current === i ? 'current' : findSet.has(i) ? 'match' : undefined}
                style={{ top: (first + k) * rowPx, height: rowPx }}
                onClick={() => setSelected(i)}
                onDoubleClick={() => kids.length && toggle(i)}
              >
                <span className="ad-jt-no" aria-hidden>
                  {pin ? (
                    <span className="ad-pin ad-jt-pin" data-low={String(pin.low)}>
                      {pin.label}
                    </span>
                  ) : (
                    lineAt(doc, n.start)
                  )}
                </span>
                <span className="ad-jt-indent" style={{ width: n.depth * INDENT * scale }} aria-hidden />
                {kids.length ? (
                  <button
                    type="button"
                    className="ad-jt-chev"
                    data-open={open}
                    tabIndex={-1}
                    aria-label={open ? 'Collapse' : 'Expand'}
                    onClick={(e) => {
                      e.stopPropagation()
                      toggle(i)
                    }}
                  >
                    <ChevronRight size={13 * scale} />
                  </button>
                ) : (
                  <span className="ad-jt-chev" aria-hidden />
                )}
                {n.kind === 'text' ? (
                  <span className="ad-jt-val ad-xt-text" title={n.value.length > 80 ? n.value : undefined}>
                    {textContent(doc, i) || n.value.trim()}
                  </span>
                ) : (
                  <ElementRow doc={doc} i={i} open={open} hitAttrs={evidence} selected={selected} onSelect={setSelected} />
                )}
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}

function selectedValue(doc: XDoc, i: number): string {
  const n = doc.nodes[i]
  if (n.kind !== 'element') return n.kind === 'text' ? textContent(doc, i) || n.value.trim() : n.value
  if (isTextLeaf(doc, i) || isMixed(doc, i)) return textContent(doc, i)
  const t = tableOf(doc, i)
  const attrs = attrsOf(doc, i).length
  const parts = [sizeLabel(doc, i)]
  if (attrs) parts.push(`${attrs} attribute${attrs === 1 ? '' : 's'}`)
  if (t) parts.push(`${t[1].toLocaleString('en')} <${t[0]}> records read as a table`)
  return parts.join(', ')
}

function findBlocks(doc: XDoc, blocks: ReadingBlock[], query: string): number[] {
  const q = query.trim().toLowerCase()
  if (!q) return []
  return blocks.flatMap((b, k) => (textContent(doc, b.node).toLowerCase().includes(q) ? [k] : []))
}

type EvidenceSets = { nodes: Set<number>; low: Set<number> }

function ElementRow({
  doc,
  i,
  open,
  hitAttrs,
  selected,
  onSelect,
}: {
  doc: XDoc
  i: number
  open: boolean
  hitAttrs: EvidenceSets
  selected: number | null
  onSelect: (n: number) => void
}) {
  const n = doc.nodes[i]
  const kids = rowChildren(doc, i)
  const table = tableOf(doc, i)
  const leaf = isTextLeaf(doc, i) && !isMixed(doc, i)
  return (
    <>
      <span className="ad-jt-name ad-xt-name">
        <span className="ad-xt-br" aria-hidden>
          &lt;
        </span>
        <span className="ad-jt-key">{n.name}</span>
        {attrsOf(doc, i).map((a) => (
          <Fragment key={a}>
            {' '}
            <span
              className="ad-xt-attr"
              data-hit={hitAttrs.nodes.has(a) ? 'evidence' : hitAttrs.low.has(a) ? 'low' : undefined}
              aria-selected={selected === a}
              title={`@${doc.nodes[a].name}`}
              onClick={(e) => {
                e.stopPropagation()
                onSelect(a)
              }}
            >
              <span className="ad-xt-aname">{doc.nodes[a].name}</span>=<span className="ad-xt-aval">"{doc.nodes[a].value}"</span>
            </span>
          </Fragment>
        ))}
        <span className="ad-xt-br" aria-hidden>
          {contentOf(doc, i).length ? '>' : '/>'}
        </span>
      </span>
      {leaf ? (
        <span className="ad-jt-val ad-xt-text" title={textContent(doc, i).length > 80 ? textContent(doc, i) : undefined}>
          {textContent(doc, i)}
        </span>
      ) : kids.length ? (
        <span className="ad-jt-val">
          <span className="ad-jt-size">
            {table && <Table2 size={12} aria-hidden />}
            {table ? `${table[1].toLocaleString('en')} records` : sizeLabel(doc, i)}
          </span>
          {!open && <span className="ad-jt-preview">{preview(doc, i)}</span>}
        </span>
      ) : null}
    </>
  )
}

function ReadingRow({
  doc,
  block,
  k,
  hit,
  pin,
  find,
  onSelect,
}: {
  doc: XDoc
  block: ReadingBlock
  k: number
  hit?: 'evidence' | 'low'
  pin?: { label: string; low: boolean }
  find?: 'current' | 'match'
  onSelect: () => void
}) {
  const props = {
    'data-block': k,
    'data-find': find,
    className: `ad-xr-block${hit ? ' ad-md-hit' : ''}`,
    'data-low': hit === 'low' ? 'true' : undefined,
    onClick: onSelect,
  }
  const pinEl = pin && (
    <span className="ad-pin ad-md-pin" data-low={String(pin.low)}>
      {pin.label}
    </span>
  )
  const n = doc.nodes[block.node]
  if (block.kind === 'heading') {
    const H = `h${Math.min(4, block.level)}` as 'h1'
    return (
      <H {...props}>
        {pinEl}
        {textContent(doc, block.node)}
      </H>
    )
  }
  if (block.kind === 'field')
    return (
      <p {...props} className={`${props.className} ad-xr-field`}>
        {pinEl}
        <span className="ad-xr-label">{n.name}</span>
        <span>{textContent(doc, block.node)}</span>
      </p>
    )
  return (
    <p {...props}>
      {pinEl}
      <Inline doc={doc} i={block.node} />
    </p>
  )
}

/** A prose element's content with its inline markup as formatting; spacing follows the source like textContent. */
function Inline({ doc, i }: { doc: XDoc; i: number }): ReactNode {
  const out: ReactNode[] = []
  let prev = -1
  for (const c of contentOf(doc, i)) {
    if (prev >= 0 && gapSpace(doc, prev, c)) out.push(' ')
    const n = doc.nodes[c]
    if (n.kind === 'text') out.push(<Fragment key={c}>{n.value.replace(/\s+/g, ' ')}</Fragment>)
    else {
      const style = inlineStyle(doc, c)
      const inner = <Inline doc={doc} i={c} />
      const title = `<${n.name}>`
      if (style === 'em')
        out.push(
          <em key={c} title={title}>
            {inner}
          </em>,
        )
      else if (style === 'strong')
        out.push(
          <strong key={c} title={title}>
            {inner}
          </strong>,
        )
      else if (style === 'code')
        out.push(
          <code key={c} title={title}>
            {inner}
          </code>,
        )
      else if (style === 'link')
        out.push(
          <span
            key={c}
            className="ad-xr-link"
            title={
              attrsOf(doc, c)
                .map((a) => `${doc.nodes[a].name}="${doc.nodes[a].value}"`)
                .join(' ') || title
            }
          >
            {inner}
          </span>,
        )
      else
        out.push(
          <span key={c} title={title}>
            {inner}
          </span>,
        )
    }
    prev = c
  }
  return out
}
