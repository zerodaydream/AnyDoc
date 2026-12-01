import type { CSSProperties } from 'react'
import type { VideoFrame } from '../../lib/api'

/** frames.json, written by backend/extraction/formats/video/extractor.py: scene i (0-based) is VideoFrame.index i + 1
 * and sprite cell i, laid out `cols` to a row at `thumb` px each. */
export type Scene = { start: number; end: number; title: string }
export type FramesDoc = {
  duration: number
  width: number
  height: number
  thumb: [w: number, h: number]
  cols: number
  scenes: Scene[]
}
/** A cited scene with the citation's number and kind. */
export type FrameMark = VideoFrame & { n: number; label?: string; low: boolean; ai: boolean }

export async function fetchFrames(url: string, signal: AbortSignal): Promise<FramesDoc> {
  const r = await fetch(url, { signal })
  if (!r.ok) throw new Error('The video could not be loaded.')
  return (await r.json()) as FramesDoc
}

/** Index of the scene on screen at `ms`: the last starting at or before it (-1 before the first). */
export function sceneAt(scenes: Scene[], ms: number): number {
  let lo = 0
  let hi = scenes.length - 1
  let found = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (scenes[mid].start <= ms) {
      found = mid
      lo = mid + 1
    } else hi = mid - 1
  }
  return found
}

/** The largest box of the picture's shape inside `w` × `h`, in whole pixels. */
export function fit(w: number, h: number, pw: number, ph: number): [number, number] {
  if (w <= 0 || h <= 0 || pw <= 0 || ph <= 0) return [0, 0]
  const s = Math.min(w / pw, h / ph)
  return [Math.floor(pw * s), Math.floor(ph * s)]
}

/** Style showing sprite cell `i` at `width` px wide. */
export function cell(doc: FramesDoc, sprite: string, i: number, width: number): CSSProperties {
  const [tw, th] = doc.thumb
  const k = width / tw
  return {
    width,
    height: Math.round(th * k),
    backgroundImage: `url(${sprite})`,
    backgroundSize: `${doc.cols * tw * k}px auto`,
    backgroundPosition: `${-(i % doc.cols) * tw * k}px ${-Math.floor(i / doc.cols) * th * k}px`,
  }
}
