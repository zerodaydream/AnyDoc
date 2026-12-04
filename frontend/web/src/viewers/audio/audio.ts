import type { AudioRegion, CorrectionEdit, Corrections, CorrectionsChange, SourceLocation, VideoFrame } from '../../lib/api'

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

/** Spoken stretches a location cites (a recording, or a video's soundtrack). */
export const audioRegions = (l: SourceLocation): AudioRegion[] => (l.kind === 'audio' || l.kind === 'video' ? l.regions : [])
/** Scenes a location cites (a video's on-screen text or picture). */
export const videoFrames = (l: SourceLocation): VideoFrame[] => (l.kind === 'video' ? l.frames : [])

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

const norm = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}'\s]/gu, '').trim()
const tokens = (s: string) => norm(s).split(/\s+/).filter(Boolean)

/** Case-insensitive phrase matches over the word sequence (punctuation ignored), as [first, end) word ranges.
 * `whole`: the last query word must match whole too (replacing), not as a prefix (finding). */
export function searchWords(words: TWord[], query: string, whole = false): [number, number][] {
  const q = tokens(query)
  if (!q.length) return []
  const w = words.map((x) => norm(x[0]))
  const out: [number, number][] = []
  for (let i = 0; i + q.length <= w.length; i++) {
    // The last query word may be a prefix ("budg" finds "budget"); the others must match whole.
    if (q.every((t, j) => (j === q.length - 1 && !whole ? w[i + j].startsWith(t) : w[i + j] === t))) out.push([i, i + q.length])
  }
  return out
}

/** The transcript as shown: the recogniser's words with the owner's corrections laid over them. Each entry (a
 * "unit") is a recogniser word or one correction; `spans[u]` is the recogniser words [start, end) unit u stands for
 * (citations and corrections count those), `was[u]` the recogniser's text where corrected. */
export type View = Indexed & { spans: [number, number][]; was: (string | null)[] }

export const recognised = (ix: Indexed, start: number, end: number) =>
  ix.words
    .slice(start, end)
    .map((w) => w[0])
    .join(' ')

export function overlay(ix: Indexed, edits: CorrectionEdit[]): View {
  const at = new Map(edits.map((e) => [e.start, e]))
  const words: TWord[] = []
  const spans: [number, number][] = []
  const was: (string | null)[] = []
  const paragraphs = ix.paragraphs
    .map((p) => {
      const first = words.length
      for (let i = p.first; i < p.first + p.words.length; ) {
        const e = at.get(i)
        if (!e) {
          words.push(ix.words[i])
          spans.push([i, i + 1])
          was.push(null)
          i++
          continue
        }
        if (e.text) {
          // The owner's words are not a guess (confidence 1); they keep the time of the words they replace.
          words.push([e.text, ix.words[i][1], ix.words[e.end - 1][2], 1])
          spans.push([i, e.end])
          was.push(recognised(ix, i, e.end))
        }
        i = e.end // an empty correction removes the words
      }
      return { ...p, first, words: words.slice(first) }
    })
    .filter((p) => p.words.length)
  return { paragraphs, words, spans, was }
}

/** The unit showing recogniser word `word` (or the one before, if that word was removed). */
export function unitOf(v: View, word: number): number {
  let lo = 0
  let hi = v.spans.length - 1
  let found = 0
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (v.spans[mid][0] <= word) {
      found = mid
      lo = mid + 1
    } else hi = mid - 1
  }
  return found
}

/** The paragraph [first, end) unit range holding unit `u`. */
export function paragraphOf(v: View, u: number): [number, number] {
  let p = v.paragraphs[0]
  for (const x of v.paragraphs) if (x.first <= u) p = x
  return [p.first, p.first + p.words.length]
}

/** A correction of units [a, b) to `text`, in recogniser word indices. */
export const editFor = (v: View, a: number, b: number, text: string): CorrectionEdit => ({
  start: v.spans[a][0],
  end: v.spans[b - 1][1],
  text: text.trim().replace(/\s+/g, ' '),
})

/** The corrections a change gives, the way the server merges them (undo, then each edit replaces those it covers),
 * so the viewer shows it before the save returns. The server's answer replaces this guess. */
export function predict(c: Corrections, ch: Omit<CorrectionsChange, 'revision'>): Corrections {
  let edits = ch.revert_all ? [] : c.edits.filter((e) => !ch.revert?.includes(e.start))
  for (const n of ch.edits ?? []) edits = [...edits.filter((e) => !(e.start < n.end && n.start < e.end)), n]
  const speakers = ch.revert_all ? {} : { ...c.speakers }
  for (const [k, name] of Object.entries(ch.speakers ?? {})) {
    const clean = (name ?? '').trim().replace(/\s+/g, ' ')
    if (clean) speakers[k] = clean
    else delete speakers[k]
  }
  return { ...c, edits: edits.sort((a, b) => a.start - b.start), speakers }
}

/** Corrections replacing every whole-word match of `query` with `replacement`, keeping the punctuation around it
 * ("Harker," -> "Parker,"). Matches never cross a paragraph or overlap. */
export function replaceAll(v: View, query: string, replacement: string): CorrectionEdit[] {
  const q = tokens(query)
  if (!q.length) return []
  const esc = q.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  const re = new RegExp(esc.join("[^\\p{L}\\p{N}']*\\s+[^\\p{L}\\p{N}']*"), 'iu')
  const out: CorrectionEdit[] = []
  let after = 0
  for (const [a, b] of searchWords(v.words, query, true)) {
    if (a < after || paragraphOf(v, a)[1] < b) continue
    const shown = v.words
      .slice(a, b)
      .map((w) => w[0])
      .join(' ')
    const text = shown.replace(re, replacement.trim())
    if (text !== shown) out.push(editFor(v, a, b, text))
    after = b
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
