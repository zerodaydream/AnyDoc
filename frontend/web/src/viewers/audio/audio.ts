import type { AudioRegion, SourceLocation } from '../../lib/api'

/** transcript.json, written by backend/extraction/formats/audio/extractor.py. Times are ms; words are numbered in
 * order across paragraphs, as AudioRegion.word_start/word_end count them. */
export type TWord = [text: string, start: number, end: number, conf: number]
export type TParagraph = { speaker: number | null; words: TWord[] }
export type TranscriptDoc = {
  duration: number
  speakers: number
  language: string
  low: number
  peaks_per_s: number
  peaks: number[]
  paragraphs: TParagraph[]
}
/** A paragraph with the index of its first word, plus the flat word list the player follows. */
export type Indexed = { paragraphs: (TParagraph & { first: number })[]; words: TWord[] }

export const audioRegions = (l: SourceLocation): AudioRegion[] => (l.kind === 'audio' ? l.regions : [])

export async function fetchTranscript(url: string, signal: AbortSignal): Promise<TranscriptDoc> {
  const r = await fetch(url, { signal })
  if (!r.ok) throw new Error('The transcript could not be loaded.')
  return (await r.json()) as TranscriptDoc
}

export function index(doc: TranscriptDoc): Indexed {
  const words: TWord[] = []
  const paragraphs = doc.paragraphs.map((p) => {
    const first = words.length
    words.push(...p.words)
    return { ...p, first }
  })
  return { paragraphs, words }
}

/** Index of the word playing at `ms`: the last word starting at or before it (-1 before the first word). */
export function wordAt(words: TWord[], ms: number): number {
  let lo = 0
  let hi = words.length - 1
  let found = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (words[mid][1] <= ms) {
      found = mid
      lo = mid + 1
    } else hi = mid - 1
  }
  return found
}

/** 12:04, or 1:02:13 past an hour (matches the backend's citation labels). */
export function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const ss = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}

export const speakerName = (speaker: number) => `Speaker ${speaker + 1}`

/** Case-insensitive phrase matches over the word sequence (punctuation ignored), as [first, end) word ranges. */
export function searchWords(words: TWord[], query: string): [number, number][] {
  const norm = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}'\s]/gu, '').trim()
  const q = norm(query).split(/\s+/).filter(Boolean)
  if (!q.length) return []
  const w = words.map((x) => norm(x[0]))
  const out: [number, number][] = []
  for (let i = 0; i + q.length <= w.length; i++) {
    // The last query word may be a prefix ("budg" finds "budget"); the others must match whole.
    if (q.every((t, j) => (j === q.length - 1 ? w[i + j].startsWith(t) : w[i + j] === t))) out.push([i, i + q.length])
  }
  return out
}

/** Peaks folded to `bars` values (max of each bucket) for a waveform that width. */
export function bucket(peaks: number[], bars: number): number[] {
  if (!peaks.length || bars <= 0) return []
  const out = new Array<number>(bars).fill(0)
  for (let i = 0; i < peaks.length; i++) {
    const b = Math.min(bars - 1, Math.floor((i * bars) / peaks.length))
    if (peaks[i] > out[b]) out[b] = peaks[i]
  }
  return out
}

export const SPEEDS = [0.75, 1, 1.25, 1.5, 2]
