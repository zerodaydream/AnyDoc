import { useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { ChevronRight, ChevronsDownUp, ChevronsUpDown, Table2 } from 'lucide-react'
import { Tooltip } from '../../components/ui/Tooltip'
import type { SourceLocation, TextLocation } from '../../lib/api'
import type { Highlight, ViewerHandle, ViewerMode, ViewerProps, ViewerState } from '../core/contract'
import { decodeText } from '../text/text'
import TextViewer from '../text/TextViewer'
import { useUiScale } from '../core/useUiScale'
import {
  ancestors,
  findNodes,
  initialExpanded,
  isTable,
  lineAt,
  nodeTextRegion,
  parseJson,
  pathOf,
  preview,
  resolveRegion,
  sizeLabel,
  typeLabel,
  visibleRows,
  type JDoc,
} from './json'
import './json.css'

const ROW = 26 // px at 100%
const INDENT = 18
const OVERSCAN = 12
const MODES: ViewerMode[] = [
  { id: 'tree', label: 'Tree' },
  { id: 'raw', label: 'Raw' },
]
const MODE_KEY = 'everydoc.jsonView'
type Mode = 'tree' | 'raw'
const SYNTAX: Record<JDoc['syntax'], [string, string]> = {
  json: ['JSON', 'Standard JSON'],
  jsonc: ['JSONC', 'JSON with comments or trailing commas. Comments are shown in Raw view and are not data.'],
  jsonl: ['JSON Lines', 'One JSON value per line; each line is a record'],
}

const jsonRegions = (l: SourceLocation) => (l.kind === 'json' ? l.regions : [])
const isContainer = (doc: JDoc, i: number) => doc.nodes[i].kind === 'object' || doc.nodes[i].kind === 'array'

/** A citation's nodes: every region resolved by span against this file's own tree. */
function evidenceNodes(doc: JDoc, location: SourceLocation): number[][] {
  return jsonRegions(location).map((r) => resolveRegion(doc, r))
}

/**
 * A JSON or JSON Lines file as a tree people can read: member names, element positions and line numbers on every
 * row, values coloured by type, containers with their size and a preview when collapsed, arrays read as tables
 * marked as such. The bar shows the selected value's JSONPath, type and full value. "Raw" shows the file text
 * (comments included) with line numbers. Citations open the branches they name, wash the exact values, pin the
 * note in the line gutter, and work in both views.
 */
export default function JsonViewer({ src, format, ref, onState }: ViewerProps) {
  const box = useRef<HTMLDivElement>(null)
  const raw = useRef<ViewerHandle>(null)
  const [doc, setDoc] = useState<JDoc | null>(null)
  const [broken, setBroken] = useState(false) // the browser couldn't build the tree: raw view only
  const [mode, setModeState] = useState<Mode>(() => (localStorage.getItem(MODE_KEY) === 'raw' ? 'raw' : 'tree'))
  const [expanded, setExpanded] = useState<Set<number>>(new Set())
  const [selected, setSelected] = useState<number | null>(null)
  const [hl, setHl] = useState<Highlight[]>([])
  const [find, setFind] = useState<{ query: string; hits: number[]; i: number } | null>(null)
  const [zoom, setScale] = useState(1) // the reader's zoom; drawn at zoom x the fluid UI scale
  const scale = zoom * useUiScale()
  const [view, setView] = useState({ top: 0, height: 600 })
  const [target, setTarget] = useState<{ node: number; center: boolean } | null>(null)
  const [rawReady, setRawReady] = useState(false)
  const onStateRef = useRef(onState)
  useEffect(() => {
    onStateRef.current = onState
  })
  const treeMode = mode === 'tree' && !broken && !!doc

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
          const d = parseJson(text, format === 'jsonl')
          setDoc(d)
          setExpanded(initialExpanded(d))
        } catch {
          setBroken(true)
        }
      })
      .catch((err: Error) => {
        if (!ctl.signal.aborted) onStateRef.current({ status: 'error', message: err.message || 'The file could not be displayed.' })
      })
    return () => ctl.abort()
  }, [src, format])

  useEffect(() => {
    if (treeMode) onStateRef.current({ status: 'ready', scale: zoom, modes: MODES, mode: 'tree' })
  }, [treeMode, zoom])

  useEffect(() => {
    const el = box.current
    if (!el || !treeMode) return
    const measure = () => setView((v) => ({ ...v, height: el.clientHeight || 600 }))
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [treeMode])

  const rows = useMemo(() => (doc ? visibleRows(doc, expanded) : []), [doc, expanded])
  const rowIndex = useMemo(() => new Map(rows.map((n, k) => [n, k])), [rows])

  // Evidence: resolved nodes per citation, the set of washed nodes, and one pin per citation on its first node.
  const evidence = useMemo(() => {
    const nodes = new Set<number>()
    const low = new Set<number>()
    const pins = new Map<number, { label: string; low: boolean }>()
    if (!doc) return { nodes, low, pins }
    for (const h of hl) {
      const found = evidenceNodes(doc, h.location).flat()
      for (const n of found) (h.lowConfidence ? low : nodes).add(n)
      if (found.length && h.label && !pins.has(found[0])) pins.set(found[0], { label: h.label, low: !!h.lowConfidence })
    }
    return { nodes, low, pins }
  }, [doc, hl])

  /** A node is washed when it, or a container around it, is evidence. */
  const hitOf = (i: number): 'evidence' | 'low' | undefined => {
    if (!doc) return undefined
    for (let n = i; n >= 0; n = doc.nodes[n].parent) {
      if (evidence.nodes.has(n)) return 'evidence'
      if (evidence.low.has(n)) return 'low'
    }
    return undefined
  }

  const reveal = (nodes: number[], focus?: number) => {
    if (!doc || !nodes.length) return
    setExpanded((prev) => {
      const next = new Set(prev)
      for (const n of nodes.slice(0, 500)) for (const a of ancestors(doc, n)) next.add(a)
      return next
    })
    const node = focus ?? nodes[0]
    setTarget({ node, center: true })
  }

  // Citations and finds place their row ~30% down, as the other viewers place evidence; keys only keep it in view.
  useLayoutEffect(() => {
    const el = box.current
    if (!target || !el) return
    const k = rowIndex.get(target.node)
    if (k === undefined) return
    const rowPx = ROW * scale
    const top = k * rowPx
    if (target.center || top < el.scrollTop || top + rowPx > el.scrollTop + el.clientHeight) {
      el.scrollTop = Math.max(0, top - el.clientHeight * 0.3)
      setView((v) => ({ ...v, top: el.scrollTop }))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- place only when asked to
  }, [target, rowIndex])

  /** Backend location -> text location for the raw view: the exact spans of the nodes it names. */
  const asText = (location: SourceLocation): TextLocation => {
    if (!doc) return { kind: 'text', regions: jsonRegions(location).map(({ char_start, char_end, line_start, line_end }) => ({ char_start, char_end, line_start, line_end })) }
    return { kind: 'text', regions: evidenceNodes(doc, location).flat().map((n) => nodeTextRegion(doc, n)) }
  }

  // The raw view mounts fresh on each switch: give it the current evidence once it has loaded.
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
      if (!treeMode || !doc) {
        const regions = jsonRegions(location)
        const r = regions[regionIndex] ?? regions[0]
        if (!r) return
        const nodes = doc ? resolveRegion(doc, r) : []
        const t = nodes.length && doc ? nodeTextRegion(doc, nodes[0]) : r
        raw.current?.navigateTo({ kind: 'text', regions: [t] })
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
      if (!treeMode || !doc) return raw.current?.search(query, previous)
      const hits = find?.query === query ? find.hits : findNodes(doc, query)
      if (!hits.length) return setFind({ query, hits, i: -1 })
      const i = find?.query === query ? (find.i + (previous ? -1 : 1) + hits.length) % hits.length : previous ? hits.length - 1 : 0
      setFind({ query, hits, i })
      setSelected(hits[i])
      reveal([hits[i]])
    },
    goToPage() {},
    setMode(id: string) {
      if (id !== 'tree' && id !== 'raw') return
      localStorage.setItem(MODE_KEY, id)
      setRawReady(false)
      setModeState(id)
      if (id === 'tree' && doc) {
        const first = hl.flatMap((h) => evidenceNodes(doc, h.location).flat())
        if (first.length) reveal(first)
      }
    },
    zoom(action) {
      if (!treeMode) return raw.current?.zoom(action)
      setScale((s) => (action === 'in' ? Math.min(2, s * 1.1) : action === 'out' ? Math.max(0.7, s / 1.1) : 1))
    },
  }))

  if (broken || (mode === 'raw' && doc))
    return <TextViewer key="raw" src={src} format="text" ref={raw} onState={rawState} />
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
  const rowPx = ROW * scale
  const first = Math.max(0, Math.floor(view.top / rowPx) - OVERSCAN)
  const last = Math.min(rows.length, Math.ceil((view.top + view.height) / rowPx) + OVERSCAN)
  const gutter = `${String(lineAt(doc, doc.text.length)).length + 1.5}ch`

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const k = selected !== null ? rowIndex.get(selected) : undefined
    const move = (to: number) => {
      const node = rows[Math.min(rows.length - 1, Math.max(0, to))]
      if (node === undefined) return
      setSelected(node)
      setTarget({ node, center: false })
    }
    if (e.key === 'ArrowDown') move(k === undefined ? 0 : k + 1)
    else if (e.key === 'ArrowUp') move(k === undefined ? 0 : k - 1)
    else if (selected !== null && e.key === 'ArrowRight' && isContainer(doc, selected)) {
      if (!expanded.has(selected)) toggle(selected)
      else if (doc.nodes[selected].children.length) move((k ?? 0) + 1)
    } else if (selected !== null && e.key === 'ArrowLeft') {
      const up = rowIndex.get(doc.nodes[selected].parent)
      if (expanded.has(selected)) toggle(selected)
      else if (up !== undefined) move(up)
    } else if (selected !== null && (e.key === 'Enter' || e.key === ' ') && isContainer(doc, selected)) toggle(selected)
    else return
    e.preventDefault()
  }

  const [syntax, syntaxTip] = SYNTAX[doc.syntax]
  const sel = selected !== null ? doc.nodes[selected] : null
  return (
    <div className="ad-json absolute inset-0 flex flex-col" style={{ ['--ad-scale' as string]: scale, ['--ad-gutter' as string]: gutter }}>
      <div className="ad-json-bar" aria-label="Selected value">
        {sel && selected !== null ? (
          <>
            <span className="ad-json-path" title={pathOf(doc, selected)}>
              <bdi dir="ltr">{pathOf(doc, selected)}</bdi>
            </span>
            <span className="ad-json-type" data-type={sel.kind}>
              {typeLabel[sel.kind]}
            </span>
            <span className="ad-json-value" title={isContainer(doc, selected) ? undefined : sel.value}>
              {isContainer(doc, selected) ? sizeLabel(doc, selected) + (isTable(doc, selected) ? ', read as a table' : '') : sel.kind === 'string' ? JSON.stringify(sel.value) : sel.value}
            </span>
          </>
        ) : (
          <span className="ad-json-hint">Select a value to see its path, type and full text</span>
        )}
        <span className="ad-json-syntax" title={syntaxTip}>
          {syntax}
        </span>
<Tooltip content="Expand all" className="contents">
        <button type="button" className="ad-json-tool" aria-label="Expand all" onClick={() => setExpanded(new Set(doc.nodes.flatMap((n, i) => (n.children.length ? [i] : []))))}>
          <ChevronsUpDown size={14} />
        </button>
        </Tooltip>
        <Tooltip content="Collapse all" className="contents">
        <button type="button" className="ad-json-tool" aria-label="Collapse all" onClick={() => setExpanded(new Set([0]))}>
          <ChevronsDownUp size={14} />
        </button>
        </Tooltip>
      </div>
      <div
        ref={box}
        className="ad-viewer relative min-h-0 flex-1 overflow-auto"
        role="tree"
        aria-label="JSON tree"
        tabIndex={0}
        onKeyDown={onKey}
        onScroll={(e) => {
          const top = e.currentTarget.scrollTop // read now: the event's target is gone when the updater runs
          setView((v) => ({ ...v, top }))
        }}
      >
        <div className="ad-jt" style={{ height: rows.length * rowPx }}>
          {rows.slice(first, last).map((i, k) => {
            const n = doc.nodes[i]
            const container = isContainer(doc, i)
            const open = expanded.has(i)
            const pin = evidence.pins.get(i)
            const hit = hitOf(i)
            const depth = Math.max(0, doc.linesMode ? n.depth : n.depth - 1)
            const parent = n.parent >= 0 ? doc.nodes[n.parent] : null
            const record = doc.linesMode && n.parent === 0
            return (
              <div
                key={i}
                role="treeitem"
                aria-level={depth + 1}
                aria-expanded={container && n.children.length ? open : undefined}
                aria-selected={selected === i}
                className="ad-jt-row"
                data-node={i}
                data-hit={hit}
                data-find={current === i ? 'current' : findSet.has(i) ? 'match' : undefined}
                style={{ top: (first + k) * rowPx, height: rowPx }}
                onClick={() => setSelected(i)}
                onDoubleClick={() => container && toggle(i)}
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
                <span className="ad-jt-indent" style={{ width: depth * INDENT * scale }} aria-hidden />
                {container && n.children.length ? (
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
                <span className="ad-jt-name">
                  {record ? (
                    <span className="ad-jt-index">line {lineAt(doc, n.start)}</span>
                  ) : n.key !== null ? (
                    <span className="ad-jt-key">{n.key === '' ? '""' : n.key}</span>
                  ) : (
                    <span className="ad-jt-index">{parent ? n.index : '$'}</span>
                  )}
                  <span className="ad-jt-colon" aria-hidden>
                    :
                  </span>
                </span>
                <Value doc={doc} i={i} open={open} />
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}

function Value({ doc, i, open }: { doc: JDoc; i: number; open: boolean }) {
  const n = doc.nodes[i]
  if (n.kind === 'object' || n.kind === 'array') {
    const table = isTable(doc, i)
    const [a, b] = n.kind === 'object' ? ['{', '}'] : ['[', ']']
    return (
      <span className="ad-jt-val" data-type={n.kind}>
        <span className="ad-jt-brace">{n.children.length && open ? a : `${a}${n.children.length ? '…' : ''}${b}`}</span>
        <span className="ad-jt-size">
          {table && <Table2 size={12} aria-hidden />}
          {table ? `${n.children.length.toLocaleString('en')} records` : sizeLabel(doc, i)}
        </span>
        {!open && n.children.length > 0 && <span className="ad-jt-preview">{preview(doc, i)}</span>}
      </span>
    )
  }
  return (
    <span className="ad-jt-val" data-type={n.kind} title={n.kind === 'string' && n.value.length > 80 ? n.value : undefined}>
      {n.kind === 'string' ? JSON.stringify(n.value) : n.value}
    </span>
  )
}
