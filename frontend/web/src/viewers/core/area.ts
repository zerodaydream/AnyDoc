import type { Rect } from '../../lib/api'
import type { AreaCapture } from './contract'

const MAX_SIDE = 1600 // px of the longest side of a selected area's picture
const MIN_SIDE = 8

/** The intrinsic pixel size of what a viewer paints a page with. */
function sizeOf(src: NonNullable<AreaCapture['source']>): [number, number] {
  if (src instanceof HTMLVideoElement) return [src.videoWidth, src.videoHeight]
  if (src instanceof HTMLImageElement) return [src.naturalWidth, src.naturalHeight]
  return [src.width, src.height]
}

/** Base64 JPEG of `crop` (normalised) of `src`, turned upright by `turn`; undefined when nothing can be read. */
export function cropJpeg(src: NonNullable<AreaCapture['source']>, crop: Rect, turn = 0): string | undefined {
  const [w, h] = sizeOf(src)
  const sx = Math.max(0, crop[0] * w)
  const sy = Math.max(0, crop[1] * h)
  const sw = Math.min(w, crop[2] * w) - sx
  const sh = Math.min(h, crop[3] * h) - sy
  if (!(sw >= MIN_SIDE && sh >= MIN_SIDE)) return undefined
  const k = Math.min(1, MAX_SIDE / Math.max(sw, sh))
  const [dw, dh] = [Math.round(sw * k), Math.round(sh * k)]
  const side = turn === 90 || turn === 270
  const c = document.createElement('canvas')
  c.width = side ? dh : dw
  c.height = side ? dw : dh
  const ctx = c.getContext('2d')
  if (!ctx) return undefined
  ctx.fillStyle = '#fff' // transparent pixels would turn black in a JPEG
  ctx.fillRect(0, 0, c.width, c.height)
  ctx.translate(c.width / 2, c.height / 2)
  ctx.rotate((turn * Math.PI) / 180)
  try {
    ctx.drawImage(src, sx, sy, sw, sh, -dw / 2, -dh / 2, dw, dh)
    return c.toDataURL('image/jpeg', 0.86).split(',')[1]
  } catch {
    return undefined // a picture from another origin can't be read back
  }
}

const meets = (a: DOMRect, b: DOMRect) => a.width > 0 && a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top

/** The text painted inside `area` (screen pixels) on `root`, in DOM order: a PDF text layer, OCR words, slide text. */
export function textIn(root: HTMLElement, area: DOMRect): string {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  const range = document.createRange()
  const out: string[] = []
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    if (!n.textContent?.trim()) continue
    range.selectNodeContents(n)
    const r = range.getBoundingClientRect()
    if (meets(r, area)) out.push(n.textContent)
  }
  return out.join(' ').replace(/\s+/g, ' ').trim()
}

/** `box` (client pixels) as a rect normalised to `el`'s box, clamped to it. */
export function normalise(el: HTMLElement, box: DOMRect): Rect {
  const r = el.getBoundingClientRect()
  const c = (v: number) => Math.min(1, Math.max(0, v))
  return [c((box.left - r.left) / r.width), c((box.top - r.top) / r.height), c((box.right - r.left) / r.width), c((box.bottom - r.top) / r.height)]
}
