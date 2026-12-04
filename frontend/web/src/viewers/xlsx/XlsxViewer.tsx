import { useCallback, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { EyeOff, SquareFunction } from 'lucide-react'
import type { CellRegion, SourceLocation } from '../../lib/api'
import type { Highlight, ViewerProps } from '../core/contract'
import { Grid, type GridHandle, type GridModel } from '../grid/Grid'
import { useGridMarks } from '../grid/marks'
import { cellInfo, columnLetter, fetchJson, findCells, readSheet, type Sheet, type SheetJson, type WorkbookIndex } from './xlsx'
import './xlsx.css'

const MIN_SCALE = 0.6
const MAX_SCALE = 2
const GUTTER = 52

type Find = { query: string; step: number; matches: [number, number, number][] } // sheet, row, col

/**
 * A workbook as sheets of a virtualised grid (viewers/grid), read from the backend's renditions (one JSON per sheet,
 * loaded when its tab opens). Rows and column letters are the spreadsheet's own, so "Summary!B6" is row 6, column B.
 * A formula bar shows the selected cell's formula and whether EveryDoc computed its result. Hidden sheets, rows and
 * columns are shown and marked, because answers may cite them. Citations open their sheet, wash the cells they read
 * and pin the note in the row gutter.
 */
export default function XlsxViewer({ renditions, ref, onState }: ViewerProps) {
  const grid = useRef<GridHandle>(null)
  const [book, setBook] = useState<WorkbookIndex | null>(null)
  const [sheets, setSheets] = useState<Map<number, Sheet>>(new Map())
  const [active, setActive] = useState(0)
  const [scale, setScale] = useState(1)
  const [hl, setHl] = useState<Highlight[]>([])
  const [find, setFind] = useState<Find | null>(null)
  const [selected, setSelected] = useState<[number, number] | null>(null)
  const pending = useRef<[number, number] | null>(null) // a cell to scroll to once its sheet is on screen
  const onStateRef = useRef(onState)
  useEffect(() => {
    onStateRef.current = onState
  })
  const sheet = sheets.get(active) ?? null

  useEffect(() => {
    if (!renditions) {
      onStateRef.current({ status: 'error', message: 'This workbook has no sheet data. Upload it again.' })
      return
    }
    const ctl = new AbortController()
    onStateRef.current({ status: 'loading' })
    fetchJson<WorkbookIndex>(`${renditions}/workbook.json`, ctl.signal)
      .then((b) => {
        if (ctl.signal.aborted) return
        setBook(b)
        setSheets(new Map())
        setActive(Math.max(0, b.sheets.findIndex((s) => s.state === 'visible')))
      })
      .catch((err: Error) => {
        if (!ctl.signal.aborted) onStateRef.current({ status: 'error', message: err.message })
      })
    return () => ctl.abort()
  }, [renditions])

  useEffect(() => {
    if (!book || !renditions || sheets.has(active)) return
    const ctl = new AbortController()
    fetchJson<SheetJson>(`${renditions}/sheet-${active}.json`, ctl.signal)
      .then((json) => {
        if (!ctl.signal.aborted) setSheets((m) => new Map(m).set(active, readSheet(json)))
      })
      .catch((err: Error) => {
        if (!ctl.signal.aborted) onStateRef.current({ status: 'error', message: err.message })
      })
    return () => ctl.abort()
  }, [book, renditions, active, sheets])

  useEffect(() => {
    if (sheet) onStateRef.current({ status: 'ready', scale })
  }, [sheet, scale])

  // Scroll once the sheet a citation or find asked for is laid out.
  useLayoutEffect(() => {
    if (sheet && pending.current) {
      const [r, c] = pending.current
      pending.current = null
      grid.current?.scrollToCell(r, c)
    }
  })

  const model = useMemo<GridModel | null>(() => {
    if (!sheet) return null
    const { json } = sheet
    return {
      label: `Sheet ${json.name}, ${json.rows} rows, ${sheet.colCount} columns`,
      colCount: sheet.colCount,
      widths: sheet.widths,
      bodyCount: Math.max(json.rows, 1),
      rowAt: (i) => i + 1,
      positionOf: (row) => row - 1,
      pinned: {
        row: null,
        cell: (c) => {
          const hidden = sheet.hiddenCols.has(c)
          return { text: columnLetter(c), title: hidden ? 'Hidden in Excel' : undefined, attrs: { 'data-letter': 'true', 'data-hidden': hidden ? 'true' : undefined } }
        },
      },
      cell: (row, c) => {
        const info = cellInfo(sheet, row, c)
        const tip = info.formula
          ? `${info.formula}${info.status === 'computed' ? '\nNo saved result; computed by EveryDoc' : info.status === 'uncomputed' ? `\nNo saved result; EveryDoc couldn't compute it: ${info.reason}` : ''}`
          : undefined
        return {
          text: info.text,
          num: info.kind === 'n' || info.kind === 'd',
          title: tip,
          attrs: {
            'data-kind': info.kind !== ' ' && info.kind !== 's' ? info.kind : undefined,
            'data-status': info.status,
            'data-hidden': sheet.hiddenCols.has(c) || sheet.hiddenRows.has(row) ? 'true' : undefined,
            'data-head': row === json.header_row ? 'true' : undefined,
          },
        }
      },
      gutter: (row) =>
        sheet.hiddenRows.has(row) ? { text: String(row), title: 'Hidden in Excel', attrs: { 'data-hidden': 'true' } } : { text: String(row) },
      gutterWidth: Math.max(GUTTER, String(json.rows).length * 8 + 28),
      merged: json.merged,
    }
  }, [sheet])

  const regions = useCallback((l: SourceLocation): CellRegion[] => (l.kind === 'xlsx' && l.sheet === active ? l.regions : []), [active])
  const { marks, pins } = useGridMarks(hl, regions)
  const evidenceSheets = useMemo(() => new Set(hl.flatMap((h) => (h.location.kind === 'xlsx' ? [h.location.sheet] : []))), [hl])
  const pick = (f: Find | null) => (f?.matches.length ? f.matches[((f.step % f.matches.length) + f.matches.length) % f.matches.length] : null)
  const hit = pick(find)
  const current: [number, number] | null = hit && hit[0] === active ? [hit[1], hit[2]] : null
  const matchSet = useMemo(() => new Set(find?.matches.filter(([s]) => s === active).map(([, r, c]) => `${r}:${c}`)), [find, active])

  /** Every sheet, loading the ones not opened yet (find searches the whole workbook). */
  const allSheets = async (): Promise<Map<number, Sheet>> => {
    if (!book || !renditions) return sheets
    const missing = book.sheets.map((_, i) => i).filter((i) => !sheets.has(i))
    if (!missing.length) return sheets
    const ctl = new AbortController()
    const loaded = await Promise.all(missing.map((i) => fetchJson<SheetJson>(`${renditions}/sheet-${i}.json`, ctl.signal)))
    const next = new Map(sheets)
    loaded.forEach((json, k) => next.set(missing[k], readSheet(json)))
    setSheets(next)
    return next
  }

  const go = (sheetIndex: number, row: number, col: number) => {
    setSelected([row, col])
    if (sheetIndex !== active) {
      pending.current = [row, col]
      setActive(sheetIndex)
    } else {
      grid.current?.scrollToCell(row, col)
    }
  }

  useImperativeHandle(ref, () => ({
    navigateTo(location: SourceLocation, regionIndex = 0) {
      if (location.kind !== 'xlsx') return
      const r = location.regions[regionIndex] ?? location.regions[0]
      if (r) go(location.sheet, r.row_start, r.col_start)
    },
    highlight: (hs: Highlight[]) => setHl(hs),
    clearHighlights: () => setHl([]),
    search(query: string, previous = false) {
      const same = find?.query === query
      const step = same ? find.step + (previous ? -1 : 1) : previous ? -1 : 0
      const show = (f: Find) => {
        setFind(f)
        const at = pick(f)
        if (at) go(at[0], at[1], at[2])
      }
      if (same) return show({ ...find, step })
      // The sheet on screen first, then the others in tab order.
      void allSheets().then((all) => {
        const order = [active, ...[...all.keys()].filter((i) => i !== active).sort((x, y) => x - y)]
        show({ query, step, matches: order.flatMap((i) => findCells(all.get(i)!, query).map(([r, c]) => [i, r, c] as [number, number, number])) })
      }).catch((err: Error) => onStateRef.current({ status: 'error', message: err.message }))
    },
    goToPage() {},
    zoom(action) {
      const el = grid.current?.element()
      if (action === 'fit-width' || action === 'fit-page') {
        const full = (model?.gutterWidth ?? GUTTER) + (sheet?.widths.reduce((a, b) => a + b, 0) ?? 0)
        setScale(el && full ? Math.min(1, Math.max(MIN_SCALE, (el.clientWidth - 2) / full)) : 1)
        return
      }
      setScale((s) => (action === 'in' ? Math.min(MAX_SCALE, s * 1.1) : Math.max(MIN_SCALE, s / 1.1)))
    },
  }))

  const info = sheet && selected ? cellInfo(sheet, selected[0], selected[1]) : null
  return (
    <div className="ad-xlsx absolute inset-0 flex flex-col">
      <div className="ad-xlsx-bar" aria-label="Selected cell">
        <span className="ad-xlsx-ref">{info?.ref ?? ''}</span>
        <SquareFunction className="ad-xlsx-fx" size={15} aria-hidden />
        <span className="ad-xlsx-content" title={info?.formula ?? info?.text}>
          {info ? (info.formula ?? info.text) : <span className="ad-xlsx-hint">Select a cell to see its formula</span>}
        </span>
        {info?.status === 'computed' && <span className="ad-xlsx-badge">Computed by EveryDoc</span>}
        {info?.status === 'uncomputed' && (
          <span className="ad-xlsx-badge" data-tone="warn" title={info.reason}>
            Not computed
          </span>
        )}
      </div>
      <div className="relative min-h-0 flex-1">
        {model && (
          <Grid
            key={active}
            ref={grid}
            model={model}
            scale={scale}
            marks={marks}
            pins={pins}
            find={{ matches: matchSet, current }}
            selected={selected}
            onCell={(r, c) => setSelected([r, c])}
            className="ad-xlsx-grid"
          />
        )}
      </div>
      {book && (
        <div className="ad-xlsx-tabs" role="tablist" aria-label="Sheets">
          {book.sheets.map((s, i) => (
            <button
              key={i}
              role="tab"
              type="button"
              aria-selected={i === active}
              data-hidden={s.state !== 'visible' ? 'true' : undefined}
              title={s.state !== 'visible' ? `${s.name} (hidden in Excel)` : s.name}
              onClick={() => {
                setSelected(null)
                setActive(i)
              }}
            >
              {s.state !== 'visible' && <EyeOff size={12} aria-label="hidden" />}
              {s.name}
              {evidenceSheets.has(i) && <span className="ad-xlsx-dot" aria-label="has evidence" />}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
