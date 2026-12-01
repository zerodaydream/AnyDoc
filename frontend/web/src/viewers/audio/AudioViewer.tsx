import { Pause, Play, RotateCcw, RotateCw } from 'lucide-react'
import { memo, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState, type CSSProperties, type RefObject } from 'react'
import type { SourceLocation } from '../../lib/api'
import type { Highlight, ViewerProps } from '../core/contract'
import { audioRegions, bucket, clock, fetchTranscript, index, searchWords, speakerName, SPEEDS, wordAt, type Indexed, type TranscriptDoc } from './audio'

type Mark = { n: number; label?: string; low: boolean; start: number; end: number; startMs: number; endMs: number }
type Doc = Omit<TranscriptDoc, 'paragraphs'> & Indexed

const FOLLOW_PAUSE_MS = 3000 // after the reader scrolls, playback stops pulling the transcript along for this long

/** Audio viewer (M11): a player with a waveform over the AAC rendition and the transcript beneath, where the word
 * being spoken follows playback, any word seeks, low-confidence words are marked and citations can be played. */
export default function AudioViewer({ renditions, ref, onState }: ViewerProps) {
  const [doc, setDoc] = useState<Doc | null>(null)
  const [loadError, setError] = useState<string | null>(null)
  const error = renditions ? loadError : 'This recording has no viewer files. Upload it again to view it.'
  const [zoom, setZoom] = useState(1)
  const [highlights, setHighlights] = useState<Highlight[]>([])
  const [find, setFind] = useState<{ query: string; matches: [number, number][]; i: number } | null>(null)
  const [target, setTarget] = useState<{ word: number; seq: number } | null>(null)
  const audioRef = useRef<HTMLAudioElement>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const stopAt = useRef<number | null>(null) // ms: a cited clip being played stops here
  const userScrolled = useRef(0)
  const onStateRef = useRef(onState)
  useEffect(() => {
    onStateRef.current = onState
  })

  useEffect(() => {
    if (!renditions) return
    const ctl = new AbortController()
    fetchTranscript(`${renditions}/transcript.json`, ctl.signal).then(
      (d) => setDoc({ ...d, ...index(d) }),
      (e: Error) => {
        if (!ctl.signal.aborted) setError(e.message || 'The recording could not be displayed.')
      },
    )
    return () => ctl.abort()
  }, [renditions])

  useEffect(() => {
    if (error) onStateRef.current({ status: 'error', message: error })
    else if (!doc) onStateRef.current({ status: 'loading' })
    else onStateRef.current({ status: 'ready', scale: zoom })
  }, [doc, error, zoom])

  // Follow playback: mark the spoken word straight in the DOM (no re-render of thousands of words), keep it in view
  // unless the reader has just scrolled, and stop a cited clip at its end.
  useEffect(() => {
    const audio = audioRef.current
    const box = scrollRef.current
    if (!doc || !audio || !box) return
    let raf = 0
    let shown = -1
    const tick = () => {
      const ms = audio.currentTime * 1000
      if (stopAt.current !== null && ms >= stopAt.current) {
        audio.pause()
        stopAt.current = null
      }
      const i = wordAt(doc.words, ms)
      if (i !== shown) {
        box.querySelector(`[data-w="${shown}"]`)?.removeAttribute('data-now')
        const el = box.querySelector<HTMLElement>(`[data-w="${i}"]`)
        el?.setAttribute('data-now', '') // an attribute React doesn't own, so re-renders keep it
        shown = i
        if (el && !audio.paused && Date.now() - userScrolled.current > FOLLOW_PAUSE_MS) {
          const r = el.getBoundingClientRect()
          const b = box.getBoundingClientRect()
          if (r.top < b.top + 80 || r.bottom > b.bottom - 40) {
            const top = r.top - b.top - box.clientHeight * 0.35
            // Glide to the next lines (an instant jump loses the reader's place), unless motion is turned down.
            if (box.scrollBy && !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) box.scrollBy({ top, behavior: 'smooth' })
            else box.scrollTop += top
          }
        }
      }
      raf = audio.paused ? 0 : requestAnimationFrame(tick)
    }
    const start = () => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(tick)
    }
    audio.addEventListener('play', start)
    audio.addEventListener('seeked', start)
    return () => {
      cancelAnimationFrame(raf)
      audio.removeEventListener('play', start)
      audio.removeEventListener('seeked', start)
    }
  }, [doc])

  // Bring a cited or found word ~30% down the transcript once laid out.
  useEffect(() => {
    const box = scrollRef.current
    const el = target && box?.querySelector<HTMLElement>(`[data-w="${target.word}"]`)
    if (!box || !el) return
    box.scrollTop += el.getBoundingClientRect().top - box.getBoundingClientRect().top - box.clientHeight * 0.3
  }, [target, zoom])

  const seek = useCallback((ms: number, play = false, until: number | null = null) => {
    const audio = audioRef.current
    if (!audio) return
    audio.currentTime = ms / 1000
    stopAt.current = until
    if (play) void audio.play().catch(() => undefined)
  }, [])

  const show = (word: number) => setTarget((t) => ({ word, seq: (t?.seq ?? 0) + 1 }))

  useImperativeHandle(ref, () => ({
    navigateTo(location: SourceLocation, regionIndex = 0) {
      const regions = audioRegions(location)
      const r = regions[regionIndex] ?? regions[0]
      if (!r) return
      show(r.word_start)
      if (audioRef.current?.paused) seek(r.start_ms) // never interrupt what the reader is listening to
    },
    highlight(hs) {
      setHighlights(hs)
    },
    clearHighlights() {
      setHighlights([])
    },
    search(query, previous = false) {
      if (!doc) return
      const fresh = !find || find.query !== query
      const matches = fresh ? searchWords(doc.words, query) : find.matches
      let i = -1
      if (matches.length) {
        const now = wordAt(doc.words, (audioRef.current?.currentTime ?? 0) * 1000)
        i = fresh ? Math.max(0, matches.findIndex((m) => m[0] >= now)) : (find.i + (previous ? -1 : 1) + matches.length) % matches.length
        show(matches[i][0])
      }
      setFind({ query, matches, i })
    },
    goToPage() {},
    zoom(action) {
      if (action === 'fit-width' || action === 'fit-page') setZoom(1)
      else setZoom((z) => Math.round(Math.min(1.8, Math.max(0.7, z * (action === 'in' ? 1.1 : 1 / 1.1))) * 100) / 100)
    },
  }))

  const marks = useMemo<Mark[]>(
    () =>
      highlights.flatMap((h, k) =>
        audioRegions(h.location).map((r) => ({
          n: k,
          label: h.label,
          low: !!h.lowConfidence,
          start: r.word_start,
          end: r.word_end,
          startMs: r.start_ms,
          endMs: r.end_ms,
        })),
      ),
    [highlights],
  )
  const found = find && find.i >= 0 ? find.matches[find.i] : null

  if (!doc) return <div className="ad-viewer absolute inset-0" />

  return (
    <div
      className="ad-viewer ad-aud absolute inset-0 flex flex-col"
      tabIndex={0}
      aria-label="Recording"
      onKeyDown={(e) => {
        const t = e.target as HTMLElement
        if (t.closest('button, input, [role="slider"]')) return
        const audio = audioRef.current
        if (!audio) return
        if (e.key === ' ') {
          e.preventDefault()
          if (audio.paused) void audio.play().catch(() => undefined)
          else audio.pause()
        } else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
          e.preventDefault()
          seek(Math.max(0, audio.currentTime * 1000 + (e.key === 'ArrowLeft' ? -5000 : 5000)))
        }
      }}
    >
      <audio ref={audioRef} src={`${renditions}/audio.m4a`} preload="metadata" />
      <Player doc={doc} audioRef={audioRef} marks={marks} seek={seek} />
      <div
        ref={scrollRef}
        className="ad-aud-scroll min-h-0 flex-1 overflow-y-auto"
        onWheel={() => (userScrolled.current = Date.now())}
        onTouchMove={() => (userScrolled.current = Date.now())}
      >
        <Transcript doc={doc} marks={marks} found={found} zoom={zoom} seek={seek} />
      </div>
    </div>
  )
}

/** Play controls, time, speed and a waveform that seeks; cited stretches sit on the waveform as clay bands. */
function Player({ doc, audioRef, marks, seek }: { doc: Doc; audioRef: RefObject<HTMLAudioElement | null>; marks: Mark[]; seek: (ms: number, play?: boolean) => void }) {
  const [playing, setPlaying] = useState(false)
  const [now, setNow] = useState(0)
  const [rate, setRate] = useState(1)
  const [width, setWidth] = useState(0)
  const [failed, setFailed] = useState(false)
  const wave = useRef<HTMLDivElement>(null)
  const dragging = useRef(false)
  const duration = doc.duration || 1

  useEffect(() => {
    const a = audioRef.current
    if (!a) return
    const sync = () => {
      setPlaying(!a.paused)
      setNow(a.currentTime * 1000)
    }
    const fail = () => setFailed(true)
    const events = ['play', 'pause', 'timeupdate', 'seeked', 'ended'] as const
    events.forEach((ev) => a.addEventListener(ev, sync))
    a.addEventListener('error', fail)
    return () => {
      events.forEach((ev) => a.removeEventListener(ev, sync))
      a.removeEventListener('error', fail)
    }
  }, [audioRef])

  useEffect(() => {
    const el = wave.current
    if (!el) return
    const ro = new ResizeObserver(() => setWidth(el.clientWidth))
    ro.observe(el)
    setWidth(el.clientWidth)
    return () => ro.disconnect()
  }, [])

  const bars = useMemo(() => bucket(doc.peaks, Math.max(1, Math.floor(width / 3))), [doc.peaks, width])
  const at = (x: number) => {
    const r = wave.current!.getBoundingClientRect()
    return Math.min(1, Math.max(0, (x - r.left) / r.width)) * duration
  }
  const toggle = () => {
    const a = audioRef.current
    if (!a) return
    if (a.paused) void a.play().catch(() => undefined)
    else a.pause()
  }
  const step = (d: number) => seek(Math.min(duration, Math.max(0, now + d)))
  const progress = Math.min(1, now / duration)

  return (
    <div className="ad-aud-player">
      <div className="flex items-center gap-1.5">
        <button type="button" className="ad-aud-play" onClick={toggle} aria-label={playing ? 'Pause' : 'Play'} disabled={failed}>
          {playing ? <Pause size={18} fill="currentColor" /> : <Play size={18} fill="currentColor" className="translate-x-px" />}
        </button>
        <button type="button" className="ad-aud-btn" onClick={() => step(-10_000)} aria-label="Back 10 seconds" title="Back 10 s" disabled={failed}>
          <RotateCcw size={15} />
        </button>
        <button type="button" className="ad-aud-btn" onClick={() => step(10_000)} aria-label="Forward 10 seconds" title="Forward 10 s" disabled={failed}>
          <RotateCw size={15} />
        </button>
        <span className="ml-1 text-[13px] tabular-nums text-muted">
          <span className="text-fg">{clock(now)}</span> / {clock(doc.duration)}
        </span>
        <button
          type="button"
          className="ad-aud-btn ml-auto w-auto px-2 text-[13px] tabular-nums"
          onClick={() => {
            const next = SPEEDS[(SPEEDS.indexOf(rate) + 1) % SPEEDS.length]
            setRate(next)
            if (audioRef.current) audioRef.current.playbackRate = next
          }}
          aria-label={`Playback speed ${rate}×`}
          title="Playback speed"
        >
          {rate}×
        </button>
      </div>
      <div
        ref={wave}
        className="ad-aud-wave"
        role="slider"
        tabIndex={0}
        aria-label="Seek"
        aria-valuemin={0}
        aria-valuemax={Math.round(duration / 1000)}
        aria-valuenow={Math.round(now / 1000)}
        aria-valuetext={`${clock(now)} of ${clock(duration)}`}
        onPointerDown={(e) => {
          dragging.current = true
          e.currentTarget.setPointerCapture(e.pointerId)
          seek(at(e.clientX))
        }}
        onPointerMove={(e) => dragging.current && seek(at(e.clientX))}
        onPointerUp={() => (dragging.current = false)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
            e.preventDefault()
            step(e.key === 'ArrowLeft' ? -5000 : 5000)
          }
        }}
      >
        {marks.map((m, i) => (
          <div
            key={i}
            className="ad-aud-band"
            data-low={m.low}
            style={{ left: `${(m.startMs / duration) * 100}%`, width: `max(3px, ${((m.endMs - m.startMs) / duration) * 100}%)` }}
          />
        ))}
        <Bars bars={bars} className="ad-aud-bars" />
        <div className="ad-aud-played" style={{ width: `${progress * 100}%` }}>
          <Bars bars={bars} className="ad-aud-bars" style={{ width }} />
        </div>
      </div>
      {failed && <p className="mt-1 text-[13px] text-danger">The recording can’t be played here. The transcript is still available.</p>}
    </div>
  )
}

function Bars({ bars, className, style }: { bars: number[]; className: string; style?: CSSProperties }) {
  return (
    <svg className={className} style={style} viewBox={`0 0 ${bars.length * 3} 100`} preserveAspectRatio="none" aria-hidden>
      {bars.map((v, i) => {
        const h = Math.max(4, v)
        return <rect key={i} x={i * 3} y={(100 - h) / 2} width={2} height={h} rx={1} />
      })}
    </svg>
  )
}

/** Paragraphs with speaker and start time; every word seeks. Memoised: playback marks words through the DOM. */
const Transcript = memo(function Transcript({
  doc,
  marks,
  found,
  zoom,
  seek,
}: {
  doc: Doc
  marks: Mark[]
  found: [number, number] | null
  zoom: number
  seek: (ms: number, play?: boolean, until?: number | null) => void
}) {
  const cited = (i: number) => marks.find((m) => i >= m.start && i < m.end)
  return (
    <div
      className="ad-aud-text"
      style={{ fontSize: `${17 * zoom}px`, lineHeight: `${30 * zoom}px` }}
      onClick={(e) => {
        const w = (e.target as HTMLElement).closest<HTMLElement>('[data-w]')
        if (!w || !window.getSelection()?.isCollapsed) return // selecting text to copy is not a seek
        seek(doc.words[Number(w.dataset.w)][1], true)
      }}
    >
      {doc.paragraphs.map((p) => (
        <section key={p.first} className="ad-aud-para" data-speaker={p.speaker ?? undefined}>
          <header>
            {p.speaker !== null && (
              <span className="ad-aud-speaker">
                <i style={{ background: `var(--spk-${p.speaker % 6})` }} />
                {speakerName(p.speaker)}
              </span>
            )}
            <button type="button" className="ad-aud-time" onClick={() => seek(p.words[0][1], true)} title="Play from here">
              {clock(p.words[0][1])}
            </button>
          </header>
          <p>
            {p.words.map((w, j) => {
              const i = p.first + j
              const m = cited(i)
              const low = w[3] < doc.low
              const isFound = found && i >= found[0] && i < found[1]
              return (
                <span key={j}>
                  {m && i === m.start && (
                    <span className="ad-aud-pin" data-low={m.low}>
                      {m.label && <span className="ad-hl ad-pin" data-low={m.low}>{m.label}</span>}
                      <button
                        type="button"
                        className="ad-aud-clip"
                        onClick={(e) => {
                          e.stopPropagation()
                          seek(m.startMs, true, m.endMs + 250)
                        }}
                        aria-label={`Play cited part, ${clock(m.startMs)} to ${clock(m.endMs)}`}
                      >
                        <Play size={11} fill="currentColor" /> Play
                      </button>
                    </span>
                  )}
                  <span
                    data-w={i}
                    className={`${m ? 'ad-aud-hit' : ''} ${low ? 'ad-aud-low' : ''} ${isFound ? 'ad-aud-found' : ''}`}
                    data-low={m?.low || undefined}
                    title={low ? `Low confidence (${Math.round(w[3] * 100)}%): the recogniser may have misheard this` : undefined}
                  >
                    {w[0]}
                  </span>{' '}
                </span>
              )
            })}
          </p>
        </section>
      ))}
    </div>
  )
})
