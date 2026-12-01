import type { ImageRegion, Rect, SourceLocation } from '../../lib/api'

/** ocr.json, written by backend/extraction/formats/image/extractor.py. Boxes are normalised 0..1, origin top-left. */
export type OcrWord = [text: string, conf: number, x0: number, y0: number, x1: number, y1: number]
export type OcrLine = { conf: number; words: OcrWord[] }
export type OcrPage = { page: number; image: string; w: number; h: number; rotation: number; lines: OcrLine[]; chars: number; unread: number }
export type OcrDoc = { pages: OcrPage[] }
export type Match = { page: number; rect: Rect }
export type Mode = 'image' | 'text'

export const LOW = 0.8 // word confidence below this is washed in warn (backend LOW_CONFIDENCE)

export const imageRegions = (l: SourceLocation): ImageRegion[] => (l.kind === 'image' ? l.regions : [])

export async function fetchOcr(url: string, signal: AbortSignal): Promise<OcrDoc> {
  const r = await fetch(url, { signal })
  if (!r.ok) throw new Error('The recognised text could not be loaded.')
  return (await r.json()) as OcrDoc
}

/** Degrees to turn a page on screen so its text reads upright: OCR reports the clockwise turn it found. */
export const uprightTurn = (p: OcrPage, extra = 0) => (((extra - p.rotation) % 360) + 360) % 360

/** On-screen width/height of a page at `scale`, after turning. */
export function shownSize(p: OcrPage, turn: number, scale: number) {
  const side = turn % 180 !== 0
  return { w: (side ? p.h : p.w) * scale, h: (side ? p.w : p.h) * scale }
}

/** Scale that fits the widest page (as turned) into `width` css px. */
export function fitScale(doc: OcrDoc, turns: Record<number, number>, width: number) {
  const widest = Math.max(1, ...doc.pages.map((p) => shownSize(p, turns[p.page] ?? uprightTurn(p), 1).w))
  return Math.max(0.05, width / widest)
}

/** Case-insensitive matches across words, each as the union of the words it spans, in reading order. */
export function searchOcr(doc: OcrDoc, query: string): Match[] {
  const q = query.trim().toLowerCase().replace(/\s+/g, ' ')
  if (!q) return []
  const out: Match[] = []
  for (const p of doc.pages)
    for (const line of p.lines) {
      let text = ''
      const starts: number[] = []
      for (const w of line.words) {
        if (text) text += ' '
        starts.push(text.length)
        text += w[0]
      }
      const low = text.toLowerCase()
      for (let at = low.indexOf(q); at >= 0; at = low.indexOf(q, at + 1)) {
        const end = at + q.length
        const hit = line.words.filter((w, i) => starts[i] < end && starts[i] + w[0].length > at)
        out.push({ page: p.page, rect: union(hit.map((w) => [w[2], w[3], w[4], w[5]] as Rect)) })
      }
    }
  return out
}

export function union(rects: Rect[]): Rect {
  return [Math.min(...rects.map((r) => r[0])), Math.min(...rects.map((r) => r[1])), Math.max(...rects.map((r) => r[2])), Math.max(...rects.map((r) => r[3]))]
}

/** Whether a word's centre lies in any of the rects (the Text view washes cited words this way). */
export function inside(w: OcrWord, rects: Rect[]) {
  const cx = (w[2] + w[4]) / 2
  const cy = (w[3] + w[5]) / 2
  return rects.some((r) => cx >= r[0] && cx <= r[2] && cy >= r[1] && cy <= r[3])
}

/** Percent box for an absolutely positioned overlay inside the page. */
export const pct = ([x0, y0, x1, y1]: Rect) => ({
  left: `${x0 * 100}%`,
  top: `${y0 * 100}%`,
  width: `${(x1 - x0) * 100}%`,
  height: `${(y1 - y0) * 100}%`,
})

/** A rect covering most of the page is a whole-picture citation: outlined, not washed. */
export const isFrame = (r: Rect) => (r[2] - r[0]) * (r[3] - r[1]) > 0.5

/** A normalised rect of the image as it appears after turning it `turn` degrees clockwise on screen. */
export function turned([x0, y0, x1, y1]: Rect, turn: number): Rect {
  if (turn === 90) return [1 - y1, x0, 1 - y0, x1]
  if (turn === 180) return [1 - x1, 1 - y1, 1 - x0, 1 - y0]
  if (turn === 270) return [y0, 1 - x1, y1, 1 - x0]
  return [x0, y0, x1, y1]
}

/** Join rects that sit on the same screen line (vertical overlap over half), left to right. */
export function joinLines(rects: Rect[]): Rect[] {
  const out: Rect[] = []
  for (const r of [...rects].sort((a, b) => a[1] - b[1] || a[0] - b[0])) {
    const last = out[out.length - 1]
    if (last && Math.min(last[3], r[3]) - Math.max(last[1], r[1]) > 0.5 * Math.min(last[3] - last[1], r[3] - r[1])) {
      out[out.length - 1] = union([last, r])
    } else out.push(r)
  }
  return out
}
