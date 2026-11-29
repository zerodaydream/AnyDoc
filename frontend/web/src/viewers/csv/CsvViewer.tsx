import { useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react'
import type { CellRegion, SourceLocation } from '../../lib/api'
import type { Highlight, ViewerProps } from '../core/contract'
import { Grid, type GridHandle, type GridModel } from '../grid/Grid'
import { useGridMarks } from '../grid/marks'
import { cellText, isNumeric, readTable, type Table } from './csv'

const MIN_SCALE = 0.6
const MAX_SCALE = 2
const SAMPLE_ROWS = 300
const MAX_FIND = 10_000
const csvRegions = (l: SourceLocation): CellRegion[] => (l.kind === 'csv' ? l.regions : [])

/** Column widths from the header and the first rows (at 100%); number columns are right-aligned. */
function measure(t: Table): { widths: number[]; numeric: boolean[] } {
  const sample = t.rows.slice(0, SAMPLE_ROWS + 1)
  const widths: number[] = []
  const numeric: boolean[] = []
  t.columns.forEach((name, c) => {
    let longest = name.length
    let filled = 0
    let nums = 0
    sample.forEach((r, i) => {
      const v = cellText(r[c] ?? '')
      longest = Math.max(longest, Math.min(48, v.length))
      if (v && (t.headerIndex === null || i > t.headerIndex)) {
        filled++
        if (isNumeric(v)) nums++
      }
    })
    widths.push(Math.min(360, Math.max(64, Math.round(longest * 7.4 + 26))))
    numeric.push(filled > 0 && nums >= 0.9 * filled)
  })
  return { widths, numeric }
}

/** Cells containing `query` (case-insensitive), as [row, col] in reading order. */
function findCells(t: Table, query: string): [number, number][] {
  const q = query.toLowerCase()
  const out: [number, number][] = []
  for (let i = 0; i < t.rows.length && out.length < MAX_FIND; i++) {
    t.rows[i].forEach((v, c) => {
      if (cellText(v).toLowerCase().includes(q)) out.push([i + 1, c])
    })
  }
  return out
}

/**
 * CSV as a virtualised grid (viewers/grid). Row numbers are the file's records, as the backend counts them. The
 * header record is pinned on top; title lines above it (the preamble) are the first body rows, so every record is
 * shown once, in file order. Citations wash their cells, pin the note in the row gutter and scroll the first cell
 * ~30% down, like the other viewers.
 */
export default function CsvViewer({ src, ref, onState }: ViewerProps) {
  const grid = useRef<GridHandle>(null)
  const [loaded, setLoaded] = useState<{ src: string; table: Table } | null>(null)
  const table = loaded?.src === src ? loaded.table : null
  const [scale, setScale] = useState(1)
  const [hl, setHl] = useState<Highlight[]>([])
  const [find, setFind] = useState<{ query: string; step: number; matches: [number, number][] } | null>(null)
  const onStateRef = useRef(onState)
  useEffect(() => {
    onStateRef.current = onState
  })

  useEffect(() => {
    const ctl = new AbortController()
    onStateRef.current({ status: 'loading' })
    fetch(src, { signal: ctl.signal })
      .then((r) => {
        if (!r.ok) throw new Error(`The file could not be loaded (${r.status}).`)
        return r.arrayBuffer()
      })
      .then((buf) => {
        if (!ctl.signal.aborted) setLoaded({ src, table: readTable(buf) })
      })
      .catch((err: Error) => {
        if (!ctl.signal.aborted) onStateRef.current({ status: 'error', message: err.message || 'The CSV file could not be displayed.' })
      })
    return () => ctl.abort()
  }, [src])

  useEffect(() => {
    if (table) onStateRef.current({ status: 'ready', scale })
  }, [table, scale])

  const base = useMemo(() => (table ? measure(table) : null), [table])
  const model = useMemo<GridModel | null>(() => {
    if (!table || !base) return null
    const hi = table.headerIndex // index in table.rows of the header record (pinned on top)
    return {
      label: `${table.columns.length} columns, ${table.rows.length} rows`,
      colCount: table.columns.length,
      widths: base.widths,
      bodyCount: table.rows.length - (hi === null ? 0 : 1),
      rowAt: (i) => (hi === null || i < hi ? i : i + 1) + 1,
      positionOf: (row) => (hi === null || row - 1 < hi ? row - 1 : row - 1 === hi ? -1 : row - 2),
      pinned: { row: hi !== null ? hi + 1 : null, cell: (c) => ({ text: cellText(table.columns[c]) }), muted: hi === null },
      cell: (row, c) => ({ text: cellText(table.rows[row - 1][c] ?? ''), num: base.numeric[c] }),
      gutter: (row) => ({ text: String(row) }),
      gutterWidth: Math.max(48, String(table.rows.length).length * 8 + 28),
    }
  }, [table, base])

  const { marks, pins } = useGridMarks(hl, csvRegions)
  const pick = (f: typeof find) => (f?.matches.length ? f.matches[((f.step % f.matches.length) + f.matches.length) % f.matches.length] : null)
  const current = pick(find)
  const matchSet = useMemo(() => new Set(find?.matches.map(([r, c]) => `${r}:${c}`)), [find])

  useImperativeHandle(ref, () => ({
    navigateTo(location: SourceLocation, regionIndex = 0) {
      const regions = csvRegions(location)
      const r = regions[regionIndex] ?? regions[0]
      if (r) grid.current?.scrollToCell(r.row_start, r.col_start)
    },
    highlight: (hs: Highlight[]) => setHl(hs),
    clearHighlights: () => setHl([]),
    search(query: string, previous = false) {
      if (!table) return
      const same = find?.query === query
      const next = {
        query,
        step: same ? find.step + (previous ? -1 : 1) : previous ? -1 : 0,
        matches: same ? find.matches : findCells(table, query),
      }
      setFind(next)
      const at = pick(next)
      if (at) grid.current?.scrollToCell(at[0], at[1])
    },
    goToPage() {},
    zoom(action) {
      const el = grid.current?.element()
      if (action === 'fit-width' || action === 'fit-page') {
        const full = (model?.gutterWidth ?? 48) + (base?.widths.reduce((a, b) => a + b, 0) ?? 0)
        setScale(el && full ? Math.min(1, Math.max(MIN_SCALE, (el.clientWidth - 2) / full)) : 1)
        return
      }
      setScale((s) => (action === 'in' ? Math.min(MAX_SCALE, s * 1.1) : Math.max(MIN_SCALE, s / 1.1)))
    },
  }))

  if (!model) return <div className="ad-viewer absolute inset-0" />
  return <Grid ref={grid} model={model} scale={scale} marks={marks} pins={pins} find={{ matches: matchSet, current }} />
}
