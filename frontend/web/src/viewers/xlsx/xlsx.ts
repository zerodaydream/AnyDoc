/**
 * A worksheet as the backend renders it (backend/extraction/formats/xlsx/extractor.py, `_rendition`). The browser
 * never parses the workbook: cell text is what the spreadsheet shows (dates in ISO form), formulas whose result the
 * file didn't save were computed by EveryDoc (or not, with the reason), so the grid shows exactly what answers cite.
 */

export type WorkbookIndex = {
  sheets: { name: string; state: 'visible' | 'hidden' | 'veryHidden'; row_count: number; column_count: number }[]
  date1904: boolean
}

export type SheetJson = {
  index: number
  name: string
  state: string
  rows: number
  cols: number
  header_row: number | null
  cells: [number, string[], string][] // row, shown texts from column A, kinds ("n" number, "d" date, "s" text...)
  formulas: Record<string, string> // "row:col" -> "=SUM(B2:B4)"
  computed: string[] // "row:col" of results EveryDoc computed (the file had none)
  uncomputed: Record<string, string> // "row:col" -> why EveryDoc couldn't compute it
  merged: [number, number, number, number][]
  hidden_rows: number[]
  hidden_cols: number[]
  widths: Record<string, number> // column -> width in characters (Excel's unit)
}

export type Sheet = {
  json: SheetJson
  rows: Map<number, { texts: string[]; kinds: string }>
  computed: Set<string>
  hiddenRows: Set<number>
  hiddenCols: Set<number>
  widths: number[] // px at 100%
  colCount: number
}

const DEFAULT_WIDTH = 64 // Excel's default 8.43 characters
const MIN_COLS = 6 // an almost empty sheet still reads as a sheet

export function columnLetter(i: number): string {
  let s = ''
  let n = i + 1
  while (n) {
    const rem = (n - 1) % 26
    s = String.fromCharCode(65 + rem) + s
    n = Math.floor((n - 1) / 26)
  }
  return s
}

/** Excel column width (characters of the default font) -> px, as Excel converts it at 100%. */
export const widthPx = (chars: number) => Math.min(480, Math.max(24, Math.round(chars * 7 + 5)))

export function readSheet(json: SheetJson): Sheet {
  const colCount = Math.max(json.cols, MIN_COLS)
  const widths = Array.from({ length: colCount }, (_, c) => (json.widths[c] != null ? widthPx(json.widths[c]) : DEFAULT_WIDTH))
  return {
    json,
    rows: new Map(json.cells.map(([r, texts, kinds]) => [r, { texts, kinds }])),
    computed: new Set(json.computed),
    hiddenRows: new Set(json.hidden_rows),
    hiddenCols: new Set(json.hidden_cols),
    widths,
    colCount,
  }
}

export type CellInfo = {
  ref: string // "B4"
  text: string
  kind: string
  formula?: string
  status?: 'computed' | 'uncomputed'
  reason?: string
}

export function cellInfo(sheet: Sheet, row: number, col: number): CellInfo {
  const r = sheet.rows.get(row)
  const key = `${row}:${col}`
  const reason = sheet.json.uncomputed[key]
  return {
    ref: `${columnLetter(col)}${row}`,
    text: r?.texts[col] ?? '',
    kind: r?.kinds[col] ?? ' ',
    formula: sheet.json.formulas[key],
    status: sheet.computed.has(key) ? 'computed' : reason ? 'uncomputed' : undefined,
    reason,
  }
}

/** Cells containing `query` (case-insensitive), as [row, col] in reading order. */
export function findCells(sheet: Sheet, query: string, max = 10_000): [number, number][] {
  const q = query.toLowerCase()
  const out: [number, number][] = []
  for (const [row, { texts }] of [...sheet.rows].sort((a, b) => a[0] - b[0])) {
    texts.forEach((t, c) => {
      if (out.length < max && t.toLowerCase().includes(q)) out.push([row, c])
    })
    if (out.length >= max) break
  }
  return out
}

/** A gzipped JSON rendition. The server sends `Content-Encoding: gzip`, so fetch already inflated it. */
export async function fetchJson<T>(url: string, signal: AbortSignal): Promise<T> {
  const r = await fetch(url, { signal })
  if (!r.ok) throw new Error(`The workbook could not be loaded (${r.status}).`)
  return (await r.json()) as T
}
