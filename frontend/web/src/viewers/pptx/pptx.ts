import type { PptxRegion, Rect, SourceLocation } from '../../lib/api'
import type { Highlight } from '../core/contract'

/** deck.json, written by backend/extraction/formats/pptx/extractor.py. Boxes are slide points, origin top-left. */
export type DeckShape = {
  id: number
  name: string
  kind: 'text' | 'title' | 'table' | 'chart' | 'smartart' | 'picture'
  box: Rect
  rot: number
  paras: string[]
  levels: number[]
  rows: string[][]
  title: string
  alt: string
  placeholder: string | null
  links: string[]
  table_name?: string
}
export type DeckComment = { author: string; text: string; date: string }
export type DeckSlide = {
  index: number
  hidden: boolean
  section: string
  title: string
  notes: string
  comments: DeckComment[]
  shapes: DeckShape[]
  unmatched: boolean
}
export type Deck = { width: number; height: number; rendered: boolean; slides: DeckSlide[] }

export type Tab = 'notes' | 'data' | 'comments'
export type Mode = 'slides' | 'grid' | 'outline'

export const pptxRegions = (l: SourceLocation): PptxRegion[] => (l.kind === 'pptx' ? l.regions : [])

/** Slide point rect -> CSS box at `scale` px per point, padded like the PDF viewer's marks. */
export function cssBox([x0, y0, x1, y1]: Rect, scale: number, pad = 1.5) {
  return { left: x0 * scale - pad, top: y0 * scale - pad, width: (x1 - x0) * scale + 2 * pad, height: (y1 - y0) * scale + 2 * pad }
}

/** Rects to wash on the slide: the cited words, else the shape's frame. Notes and comments are washed in the panel. */
export function slideRects(r: PptxRegion): Rect[] {
  if (r.part === 'notes' || r.part === 'comment') return []
  return r.rects.length ? r.rects : r.box ? [r.box] : []
}

/** The panel tab a region belongs in, if any: notes, comments, or the data of a cited table / chart. */
export function tabFor(r: PptxRegion): Tab | null {
  if (r.part === 'notes') return 'notes'
  if (r.part === 'comment') return 'comments'
  if (r.cells?.length) return 'data'
  return null
}

/** Slides holding evidence, each with the lowest citation label shown on it. */
export function citedSlides(hs: Highlight[]): Map<number, string> {
  const out = new Map<number, string>()
  for (const h of hs) for (const r of pptxRegions(h.location)) if (!out.has(r.slide)) out.set(r.slide, h.label ?? '')
  return out
}

/** Tables and charts on a slide, in the order the backend names them ("slide 3 table 1"). */
export const dataShapes = (s: DeckSlide) => s.shapes.filter((sh) => (sh.kind === 'table' || sh.kind === 'chart') && sh.rows.length >= 2)

/** Everything a reader can find on a slide, as searchable pieces. */
export function slideTexts(s: DeckSlide): { text: string; where: 'slide' | 'notes' | 'comments'; shape?: number }[] {
  const out: { text: string; where: 'slide' | 'notes' | 'comments'; shape?: number }[] = []
  for (const sh of s.shapes) {
    const parts = [...sh.paras, sh.title, sh.alt, ...sh.rows.flat()].filter(Boolean)
    if (parts.length) out.push({ text: parts.join('\n'), where: 'slide', shape: sh.id })
  }
  if (s.notes) out.push({ text: s.notes, where: 'notes' })
  for (const c of s.comments) out.push({ text: `${c.author}\n${c.text}`, where: 'comments' })
  return out
}

export type Match = { slide: number; where: 'slide' | 'notes' | 'comments'; shape?: number }

/** Case-insensitive matches in deck order: one per shape, notes or comment that contains the query. */
export function searchDeck(deck: Deck, query: string): Match[] {
  const q = query.trim().toLocaleLowerCase()
  if (!q) return []
  return deck.slides.flatMap((s) =>
    slideTexts(s)
      .filter((t) => t.text.toLocaleLowerCase().includes(q))
      .map((t) => ({ slide: s.index, where: t.where, shape: t.shape })),
  )
}

/** Scale that fits a slide inside a box (letterboxed), never below a usable size. */
export function fitScale(deck: Pick<Deck, 'width' | 'height'>, width: number, height: number): number {
  if (width <= 0 || height <= 0) return 1
  return Math.max(0.1, Math.min(width / deck.width, height / deck.height))
}

/** "Slide 7", plus the title when the slide has one. */
export const slideName = (s: DeckSlide) => (s.title ? `Slide ${s.index}: ${s.title}` : `Slide ${s.index}`)

/** Sections as runs of slides, for the jump menu and the filmstrip's dividers. */
export function sections(deck: Deck): { name: string; first: number; count: number }[] {
  const out: { name: string; first: number; count: number }[] = []
  for (const s of deck.slides) {
    const last = out[out.length - 1]
    if (s.section && last?.name === s.section && last.first + last.count === s.index) last.count++
    else if (s.section) out.push({ name: s.section, first: s.index, count: 1 })
  }
  return out
}

/** Swipe on the stage: a mostly horizontal drag past 48 px turns the slide (left drag = next). */
export function swipe(dx: number, dy: number): -1 | 0 | 1 {
  if (Math.abs(dx) < 48 || Math.abs(dx) < 1.5 * Math.abs(dy)) return 0
  return dx < 0 ? 1 : -1
}

/** Cell (row 1-based, col 0-based) is inside a cited region. */
export const inCells = (cells: PptxRegion['cells'], row: number, col: number) =>
  !!cells?.some((c) => c.row_start <= row && row <= c.row_end && c.col_start <= col && col <= c.col_end)

/** deck.json. The server sends `Content-Encoding: gzip`, so fetch already inflated it. */
export async function fetchDeck(url: string, signal: AbortSignal): Promise<Deck> {
  const r = await fetch(url, { signal })
  if (!r.ok) throw new Error(`The presentation could not be loaded (${r.status}).`)
  return (await r.json()) as Deck
}
