import { useImperativeHandle, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type Ref } from 'react'
import type { CellRegion } from '../../lib/api'
import './grid.css'

/**
 * A virtualised grid of cells, shared by the table viewers (CSV, XLSX). Only the rows and columns in view are in the
 * DOM. One row is pinned on top (a header record, or column letters); body rows are absolutely positioned, so a
 * million-row sheet costs what fits on screen. Format viewers supply the model; this component knows no format.
 */

export const ROW_H = 28 // px at 100%
const OVERSCAN = 8

export type GridCell = {
  text: string
  num?: boolean // right-aligned
  title?: string // tooltip
  attrs?: Record<string, string | undefined> // extra data-* attributes (kind, computed, hidden...)
}

export type GridModel = {
  label: string // aria-label of the grid
  colCount: number
  widths: number[] // px at 100%
  bodyCount: number // rows below the pinned one
  rowAt: (i: number) => number // body position -> row number
  positionOf: (row: number) => number // row number -> body position; -1 = the pinned row
  pinned: { row: number | null; cell: (col: number) => GridCell; muted?: boolean; role?: 'columnheader' }
  cell: (row: number, col: number) => GridCell
  gutter: (row: number) => { text: string; title?: string; attrs?: Record<string, string | undefined> }
  gutterWidth: number // px at 100%
  merged?: [number, number, number, number][] // r0, c0, r1, c1 (row numbers, inclusive): drawn as one cell
}

export type Mark = CellRegion & { low: boolean }

export type GridHandle = {
  scrollToCell(row: number, col: number): void
  element(): HTMLDivElement | null
}

type Props = {
  model: GridModel
  scale: number
  marks: Mark[]
  pins: Map<number, { label: string; low: boolean }>
  find?: { matches: Set<string>; current: [number, number] | null }
  selected?: [number, number] | null
  onCell?: (row: number, col: number) => void
  ref: Ref<GridHandle>
  className?: string
}

/** Index of the last column starting at or before `x`. */
function colAt(lefts: number[], x: number): number {
  let lo = 0
  let hi = lefts.length - 1
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (lefts[mid] <= x) lo = mid
    else hi = mid - 1
  }
  return Math.max(0, lo)
}

export function Grid({ model, scale, marks, pins, find, selected, onCell, ref, className }: Props) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [view, setView] = useState({ top: 0, left: 0, w: 0, h: 0 })
  const rowH = ROW_H * scale
  const gutter = model.gutterWidth * scale
  const lefts = useMemo(() => {
    const out: number[] = []
    let x = 0
    for (const w of model.widths) {
      out.push(x * scale)
      x += w
    }
    return out
  }, [model.widths, scale])
  const total = useMemo(() => model.widths.reduce((a, b) => a + b, 0) * scale, [model.widths, scale])
  const width = gutter + total

  useLayoutEffect(() => {
    const el = containerRef.current
    if (!el) return
    const sync = () => setView({ top: el.scrollTop, left: el.scrollLeft, w: el.clientWidth, h: el.clientHeight })
    sync()
    const ro = new ResizeObserver(sync)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const topOf = (row: number) => {
    const p = model.positionOf(row)
    return p < 0 ? 0 : rowH * (p + 1)
  }

  useImperativeHandle(ref, () => ({
    scrollToCell(row: number, col: number) {
      const el = containerRef.current
      if (!el) return
      const x = lefts[col] ?? 0
      const w = (model.widths[col] ?? 0) * scale
      el.scrollTop = Math.max(0, topOf(row) - el.clientHeight * 0.3)
      if (x < el.scrollLeft || x + w > el.scrollLeft + el.clientWidth - gutter) el.scrollLeft = Math.max(0, x - 16 * scale)
      setView({ top: el.scrollTop, left: el.scrollLeft, w: el.clientWidth, h: el.clientHeight })
    },
    element: () => containerRef.current,
  }))

  const firstCol = colAt(lefts, Math.max(0, view.left - gutter))
  const lastCol = colAt(lefts, view.left + view.w)
  const cols: number[] = []
  for (let c = Math.max(0, firstCol - 1); c <= Math.min(model.colCount - 1, lastCol + 1); c++) cols.push(c)
  const first = Math.max(0, Math.floor(view.top / rowH) - 1 - OVERSCAN)
  const last = Math.min(model.bodyCount - 1, Math.ceil((view.top + view.h) / rowH) + OVERSCAN)
  const positions: number[] = []
  for (let i = first; i <= last; i++) positions.push(i)

  // Merged ranges in view: the anchor cell is drawn once over the whole range; the cells it covers are skipped.
  const merges = useMemo(() => model.merged ?? [], [model.merged])
  const covered = useMemo(() => {
    const s = new Set<string>()
    for (const [r0, c0, r1, c1] of merges) for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) s.add(`${r}:${c}`)
    return s
  }, [merges])
  const firstRow = positions.length ? model.rowAt(positions[0]) : 0
  const lastRow = positions.length ? model.rowAt(positions[positions.length - 1]) : -1
  const mergesInView = merges.filter(([r0, c0, r1, c1]) => r1 >= firstRow && r0 <= lastRow && c1 >= cols[0] && c0 <= cols[cols.length - 1])

  const state = (row: number, col: number) => {
    const m = marks.find((r) => row >= r.row_start && row <= r.row_end && col >= r.col_start && col <= r.col_end)
    const isCurrent = find?.current?.[0] === row && find.current[1] === col
    const isFind = !isCurrent && !!find?.matches.has(`${row}:${col}`)
    return {
      'data-hit': m ? (m.low ? 'low' : 'evidence') : undefined,
      'data-find': isCurrent ? 'current' : isFind ? 'match' : undefined,
      'data-selected': selected && selected[0] === row && selected[1] === col ? 'true' : undefined,
    }
  }

  const gutterCell = (row: number | null) => {
    const pin = row !== null ? pins.get(row) : undefined
    const g = row !== null ? model.gutter(row) : { text: '' }
    return (
      <div className="ad-grid-gutter" role="rowheader" style={{ width: gutter }} title={g.title} {...g.attrs}>
        {pin ? (
          <span className="ad-pin ad-grid-pin" data-low={String(pin.low)}>
            {pin.label}
          </span>
        ) : (
          g.text
        )}
      </div>
    )
  }

  const cellEl = (row: number, c: number, cell: GridCell, role: 'gridcell' | 'columnheader', style?: CSSProperties) => (
    <div
      key={c}
      role={role}
      aria-colindex={c + 1}
      className="ad-grid-cell"
      data-num={cell.num ? 'true' : undefined}
      title={cell.title ?? (cell.text.length > 30 ? cell.text : undefined)}
      style={{ left: gutter + lefts[c], width: model.widths[c] * scale, ...style }}
      onClick={onCell && role === 'gridcell' ? () => onCell(row, c) : undefined}
      {...cell.attrs}
      {...state(row, c)}
    >
      {cell.text}
    </div>
  )

  const pinnedRow = model.pinned.row
  return (
    <div
      ref={containerRef}
      className={`ad-viewer ad-grid absolute inset-0 overflow-auto ${className ?? ''}`}
      tabIndex={0}
      aria-label="Document"
      onScroll={(e) => {
        const el = e.currentTarget
        setView({ top: el.scrollTop, left: el.scrollLeft, w: el.clientWidth, h: el.clientHeight })
      }}
      style={{ '--ad-scale': scale, '--ad-row': `${rowH}px` } as CSSProperties}
    >
      <div
        role="grid"
        aria-label={model.label}
        aria-rowcount={model.bodyCount + 1}
        aria-colcount={model.colCount}
        className="ad-grid-body"
        style={{ width, height: rowH * (model.bodyCount + 1) }}
      >
        <div role="row" aria-rowindex={1} className="ad-grid-head" style={{ width, height: rowH }} data-header={String(!model.pinned.muted)}>
          {gutterCell(pinnedRow)}
          {cols.map((c) => cellEl(pinnedRow ?? 0, c, model.pinned.cell(c), model.pinned.role ?? 'columnheader'))}
        </div>
        {positions.map((i) => {
          const row = model.rowAt(i)
          return (
            <div key={row} role="row" aria-rowindex={i + 2} data-row={row} className="ad-grid-row" style={{ top: rowH * (i + 1), width, height: rowH }}>
              {gutterCell(row)}
              {cols.map((c) => (covered.has(`${row}:${c}`) ? null : cellEl(row, c, model.cell(row, c), 'gridcell')))}
            </div>
          )
        })}
        {mergesInView.map(([r0, c0, r1, c1]) => {
          const top = topOf(r0)
          const height = topOf(r1) - top + rowH
          const w = lefts[c1] - lefts[c0] + model.widths[c1] * scale
          return (
            <div key={`m${r0}:${c0}`} className="ad-grid-merge" style={{ top, height, width }}>
              {cellEl(r0, c0, model.cell(r0, c0), 'gridcell', { width: w, height })}
            </div>
          )
        })}
      </div>
    </div>
  )
}
