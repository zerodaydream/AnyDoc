import { QueryClientContext } from '@tanstack/react-query'
import { Pause, Play, RotateCcw, RotateCw, Undo2 } from 'lucide-react'
import { Tooltip } from '../../components/ui/Tooltip'
import { memo, useCallback, useContext, useEffect, useImperativeHandle, useMemo, useRef, useState, type CSSProperties, type RefObject } from 'react'
import { ApiError, type Corrections, type CorrectionsChange, type Rect, type SourceLocation } from '../../lib/api'
import type { Highlight, ViewerProps } from '../core/contract'
import { useViewerSource } from '../core/source'
import { CorrectBar } from '../audio/CorrectBar'
import {
  audioRegions,
  bucket,
  clock,
  editFor,
  fetchTranscript,
  index,
  paragraphOf,
  overlay,
  predict,
  searchWords,
  speakerName,
  SPEEDS,
  unitOf,
  wordAt,
  type Indexed,
  type TranscriptDoc,
  type View,
  videoFrames,
} from '../audio/audio'
import { fetchFrames, sceneAt, type FrameMark, type FramesDoc } from '../video/video'
import { SceneStrip, VideoStage } from '../video/VideoStage'
import { useUiScale } from '../core/useUiScale'
import './media.css'

type Mark = { n: number; label?: string; low: boolean; start: number; end: number; startMs: number; endMs: number }
type Band = { startMs: number; endMs: number; low: boolean }
type Doc = Omit<TranscriptDoc, 'paragraphs'> & Indexed
type Mode = 'listen' | 'correct'
type Editing = { a: number; b: number } | { speaker: number }
type Names = Record<string, string>

const FOLLOW_PAUSE_MS = 3000 // after the reader scrolls, playback stops pulling the transcript along for this long
const MODES = {
  audio: [
    { id: 'listen', label: 'Listen' },
    { id: 'correct', label: 'Correct' },
  ],
  video: [
    { id: 'listen', label: 'Watch' },
    { id: 'correct', label: 'Correct' },
  ],
}
const NO_CORRECTIONS: Corrections = { revision: 0, edits: [], speakers: {}, updated_at: null }
const SCENE_LEAD_MS = 400 // a cited scene is shown this far past its start, clear of the cut into it

/** Recording viewer for audio (M11) and video (M12): a player with a waveform over the playback rendition and the
 * transcript beneath, where the word being spoken follows playback, any word seeks, low-confidence words are marked
 * and citations can be played. A video adds the picture, with cited on-screen text boxed over it, and a strip of its
 * scenes. In Correct mode the owner fixes misheard words and names speakers; corrections are laid over the
 * recogniser's transcript (which never changes), so word indices, times and citations keep working. */
export function MediaViewer({ src, renditions, ref, onState, kind }: ViewerProps & { kind: 'audio' | 'video' }) {
  const id = src.split('/').at(-2) ?? '' // src is /api/documents/{id}/file
  const source = useViewerSource(id)
  const canCorrect = !!source.correct
  // Read-only on share pages: no Correct mode.
  const modes = useMemo(() => (canCorrect ? MODES[kind] : MODES[kind].filter((m) => m.id !== 'correct')), [canCorrect, kind])
  const qc = useContext(QueryClientContext)
  const [doc, setDoc] = useState<Doc | null>(null)
  const [corrections, setCorrections] = useState<Corrections | null>(null)
  const [mode, setMode] = useState<Mode>('listen')
  const [editing, setEditing] = useState<Editing | null>(null)
  const [busy, setBusy] = useState(false) // saves still in flight; the screen already shows them
  const saved = useRef(0) // the revision the server last confirmed: each queued save builds on it
  const queue = useRef<Promise<void>>(Promise.resolve())
  const pending = useRef(0)
  const [notice, setNotice] = useState<string | null>(null)
  const [loadError, setError] = useState<string | null>(null)
  const [frames, setFrames] = useState<FramesDoc | null>(null)
  const [focus, setFocus] = useState<{ index: number; seq: number } | null>(null) // a scene brought into view
  const error = renditions ? loadError : 'This recording has no viewer files. Upload it again to view it.'
  const [zoom, setZoom] = useState(1)
  const ui = useUiScale() // 100% zoom draws at the fluid UI scale
  const [highlights, setHighlights] = useState<Highlight[]>([])
  const [find, setFind] = useState<{ query: string; matches: [number, number][]; i: number } | null>(null)
  const [target, setTarget] = useState<{ word: number; seq: number } | null>(null)
  const audioRef = useRef<HTMLMediaElement>(null)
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
    if (kind === 'video')
      fetchFrames(`${renditions}/frames.json`, ctl.signal).then(setFrames, (e: Error) => {
        if (!ctl.signal.aborted) setError(e.message || 'The video could not be displayed.')
      })
    // Without corrections (none saved, or they can't be read) the recogniser's transcript shows as it is.
    source.corrections().then(
      (c) => {
        if (ctl.signal.aborted) return
        saved.current = c.revision
        setCorrections(c)
      },
      () => !ctl.signal.aborted && setCorrections(NO_CORRECTIONS),
    )
    return () => ctl.abort()
  }, [renditions, source, kind])

  const loaded = useMemo(() => (doc && corrections ? overlay(doc, corrections.edits) : null), [doc, corrections])
  const view = kind === 'video' && !frames ? null : loaded
  const names = corrections?.speakers ?? {}

  useEffect(() => {
    if (error) onStateRef.current({ status: 'error', message: error })
    else if (!view) onStateRef.current({ status: 'loading' })
    else onStateRef.current({ status: 'ready', scale: zoom, modes, mode })
  }, [view, error, zoom, mode, modes])

  /** Show a change at once and save it in the background, one save at a time, each on the last confirmed revision.
   * A refused save (changed elsewhere, overlap) reloads what the server has. */
  const save = useCallback(
    (change: Omit<CorrectionsChange, 'revision'>) => {
      const correct = source.correct
      if (!corrections || !correct) return
      setEditing(null) // the view changes under any open editor
      setNotice(null)
      setCorrections((c) => c && predict(c, change))
      pending.current += 1
      setBusy(true)
      queue.current = queue.current.then(async () => {
        try {
          const done = await correct({ ...change, revision: saved.current })
          saved.current = done.revision
          if (pending.current === 1) setCorrections(done) // later changes are still on screen, ahead of it
          void qc?.invalidateQueries({ queryKey: ['document', id] }) // its corrected_at dates earlier answers
        } catch (e) {
          const fresh = await source.corrections().catch(() => null)
          if (fresh) {
            saved.current = fresh.revision
            setCorrections(fresh)
          }
          setNotice(
            e instanceof ApiError && e.code === 'stale'
              ? 'The transcript was changed elsewhere, so it was reloaded. Make your change again.'
              : e instanceof Error
                ? e.message
                : 'The correction could not be saved.',
          )
        } finally {
          pending.current -= 1
          setBusy(pending.current > 0)
        }
      })
    },
    [corrections, id, qc, source],
  )

  // Follow playback: mark the spoken word straight in the DOM (no re-render of thousands of words), keep it in view
  // unless the reader has just scrolled, and stop a cited clip at its end.
  useEffect(() => {
    const audio = audioRef.current
    const box = scrollRef.current
    if (!view || !audio || !box) return
    let raf = 0
    let shown = -1
    const tick = () => {
      const ms = audio.currentTime * 1000
      if (stopAt.current !== null && ms >= stopAt.current) {
        audio.pause()
        stopAt.current = null
      }
      const i = wordAt(view.words, ms)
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
  }, [view])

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
      const scenes = videoFrames(location)
      const f = scenes[regionIndex] ?? scenes[0]
      if (f) {
        // On-screen evidence: show the scene, paused, with the cited words boxed over the picture.
        setFocus((x) => ({ index: f.index, seq: (x?.seq ?? 0) + 1 }))
        audioRef.current?.pause()
        seek(Math.min(f.start_ms + SCENE_LEAD_MS, (f.start_ms + f.end_ms) / 2))
        return
      }
      const regions = audioRegions(location)
      const r = regions[regionIndex] ?? regions[0]
      if (!r || !view) return
      show(unitOf(view, r.word_start))
      if (audioRef.current?.paused) seek(r.start_ms) // never interrupt what the reader is listening to
    },
    highlight(hs) {
      setHighlights(hs)
    },
    clearHighlights() {
      setHighlights([])
    },
    search(query, previous = false) {
      if (!view) return
      const fresh = !find || find.query !== query
      const matches = fresh ? searchWords(view.words, query) : find.matches
      let i = -1
      if (matches.length) {
        const now = wordAt(view.words, (audioRef.current?.currentTime ?? 0) * 1000)
        i = fresh ? Math.max(0, matches.findIndex((m) => m[0] >= now)) : (find.i + (previous ? -1 : 1) + matches.length) % matches.length
        show(matches[i][0])
      }
      setFind({ query, matches, i })
    },
    goToPage() {},
    setMode(m) {
      setMode(m === 'correct' ? 'correct' : 'listen')
      setEditing(null)
      setNotice(null)
    },
    zoom(action) {
      if (action === 'fit-width' || action === 'fit-page') setZoom(1)
      else setZoom((z) => Math.round(Math.min(1.8, Math.max(0.7, z * (action === 'in' ? 1.1 : 1 / 1.1))) * 100) / 100)
    },
    // A drag over the picture draws an area on the frame on screen (the transcript selects text as usual).
    areaSurface(target) {
      return kind === 'video' && frames ? target.closest<HTMLElement>('.ad-vid-frame') : null
    },
    captureArea(_surface, box) {
      const v = audioRef.current
      if (!frames || !(v instanceof HTMLVideoElement)) return null
      v.pause() // the frame asked about stays on screen
      const ms = Math.floor(v.currentTime * 1000)
      const i = sceneAt(frames.scenes, ms)
      const scene = frames.scenes[i]
      if (!scene) return null
      const r4 = (x: number) => Math.round(x * 10_000) / 10_000
      return {
        location: {
          kind: 'video',
          regions: [],
          frames: [{ index: i + 1, start_ms: ms, end_ms: Math.max(ms + 1, scene.end), rects: [box.map(r4) as Rect] }],
        },
        label: clock(ms),
        source: v,
        crop: box,
      }
    },
  }))

  // Citations count recogniser words; shown on the units standing for them.
  const marks = useMemo<Mark[]>(
    () =>
      !view
        ? []
        : highlights.flatMap((h, k) =>
            audioRegions(h.location).map((r) => ({
              n: k,
              label: h.label,
              low: !!h.lowConfidence,
              start: unitOf(view, r.word_start),
              end: unitOf(view, r.word_end - 1) + 1,
              startMs: r.start_ms,
              endMs: r.end_ms,
            })),
          ),
    [highlights, view],
  )
  const frameMarks = useMemo<FrameMark[]>(
    () =>
      highlights.flatMap((h, k) =>
        videoFrames(h.location).map((f) => ({ n: k, label: h.label, low: !!h.lowConfidence, ai: !!h.ai, ...f })),
      ),
    [highlights],
  )
  const bands = useMemo<Band[]>(
    () => [...marks, ...frameMarks.map((f) => ({ startMs: f.start_ms, endMs: f.end_ms, low: f.low }))],
    [marks, frameMarks],
  )
  const found = find && find.i >= 0 ? find.matches[find.i] : null

  // Stable callbacks for the memoised transcript.
  const latest = useRef({ view, save })
  useEffect(() => {
    latest.current = { view, save }
  })
  const onWords = useCallback((a: number, b: number, text: string) => {
    const { view: v, save: s } = latest.current
    if (!v) return
    const e = editFor(v, a, b, text)
    if (e.text === v.words.slice(a, b).map((w) => w[0]).join(' ')) return setEditing(null) // unchanged
    void s({ edits: [e] })
  }, [])
  const onRestore = useCallback((a: number, b: number) => {
    const { view: v, save: s } = latest.current
    if (!v) return
    void s({ revert: v.spans.slice(a, b).filter((_, k) => v.was[a + k] !== null).map((sp) => sp[0]) })
  }, [])
  const onName = useCallback((speaker: number, name: string) => void latest.current.save({ speakers: { [speaker]: name.trim() || null } }), [])

  if (!doc || !view) return <div className="ad-viewer absolute inset-0" />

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
      {kind === 'video' && frames ? (
        <VideoStage
          mediaRef={audioRef as RefObject<HTMLVideoElement | null>}
          src={`${renditions}/video.mp4`}
          poster={frames.scenes.length ? `${renditions}/poster.webp` : undefined}
          frames={frames}
          marks={frameMarks}
        />
      ) : (
        <audio ref={audioRef as RefObject<HTMLAudioElement | null>} src={`${renditions}/audio.m4a`} preload="metadata" />
      )}
      <Player doc={doc} audioRef={audioRef} marks={bands} seek={seek} />
      {kind === 'video' && frames && (
        <SceneStrip
          mediaRef={audioRef as RefObject<HTMLVideoElement | null>}
          sprite={`${renditions}/frames.webp`}
          frames={frames}
          marks={frameMarks}
          focus={focus}
          seek={seek}
        />
      )}
      {mode === 'correct' && (
        <CorrectBar
          view={view}
          count={corrections!.edits.length + Object.keys(names).length}
          busy={busy}
          notice={notice}
          onReplace={(edits) => void save({ edits })}
          onUndoAll={() => void save({ revert_all: true })}
        />
      )}
      <div
        ref={scrollRef}
        className="ad-aud-scroll min-h-0 flex-1 overflow-y-auto"
        onWheel={() => (userScrolled.current = Date.now())}
        onTouchMove={() => (userScrolled.current = Date.now())}
      >
        {!view.words.length && <p className="ad-aud-empty">No speech was found in this {kind === 'video' ? 'video' : 'recording'}.</p>}
        <Transcript
          view={view}
          low={doc.low}
          names={names}
          mode={mode}
          editing={editing}
          marks={marks}
          found={found}
          zoom={zoom * ui}
          seek={seek}
          setEditing={setEditing}
          onWords={onWords}
          onRestore={onRestore}
          onName={onName}
        />
      </div>
    </div>
  )
}

/** Play controls, time, speed and a waveform that seeks; cited stretches sit on the waveform as clay bands. */
function Player({ doc, audioRef, marks, seek }: { doc: Doc; audioRef: RefObject<HTMLMediaElement | null>; marks: Band[]; seek: (ms: number, play?: boolean) => void }) {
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
        <Tooltip content={playing ? 'Pause' : 'Play'}>
          <button type="button" className="ad-aud-play" onClick={toggle} aria-label={playing ? 'Pause' : 'Play'} disabled={failed}>
            {playing ? <Pause size={18} fill="currentColor" /> : <Play size={18} fill="currentColor" className="translate-x-px" />}
          </button>
        </Tooltip>
        <Tooltip content="Back 10s">
          <button type="button" className="ad-aud-btn" onClick={() => step(-10_000)} aria-label="Back 10s" disabled={failed}>
            <RotateCcw size={15} />
          </button>
        </Tooltip>
        <Tooltip content="Forward 10s">
          <button type="button" className="ad-aud-btn" onClick={() => step(10_000)} aria-label="Forward 10s" disabled={failed}>
            <RotateCw size={15} />
          </button>
        </Tooltip>
        <span className="ml-1 text-[0.8125rem] tabular-nums text-muted">
          <span className="text-fg">{clock(now)}</span> / {clock(doc.duration)}
        </span>
        <Tooltip content="Playback speed" className="ml-auto block">
        <button
          type="button"
          className="ad-aud-btn ad-aud-speed"
          onClick={() => {
            const next = SPEEDS[(SPEEDS.indexOf(rate) + 1) % SPEEDS.length]
            setRate(next)
            if (audioRef.current) audioRef.current.playbackRate = next
          }}
          aria-label={`Playback speed ${rate}×`}
        >
          {rate}×
        </button>
        </Tooltip>
      </div>
      <div
        ref={wave}
        className="ad-aud-wave"
        data-empty={!doc.peaks.length || undefined}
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
      {failed && <p className="mt-1 text-[0.8125rem] text-danger">The recording can’t be played here. The transcript is still available.</p>}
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

/** Paragraphs with speaker and start time; every word seeks. In Correct mode a click (or a selection within a
 * paragraph) opens an editor on those words and a speaker opens a name field. Memoised: playback marks words
 * through the DOM. */
const Transcript = memo(function Transcript({
  view,
  low,
  names,
  mode,
  editing,
  marks,
  found,
  zoom,
  seek,
  setEditing,
  onWords,
  onRestore,
  onName,
}: {
  view: View
  low: number
  names: Names
  mode: Mode
  editing: Editing | null
  marks: Mark[]
  found: [number, number] | null
  zoom: number
  seek: (ms: number, play?: boolean, until?: number | null) => void
  setEditing: (e: Editing | null) => void
  onWords: (a: number, b: number, text: string) => void
  onRestore: (a: number, b: number) => void
  onName: (speaker: number, name: string) => void
}) {
  const cited = (i: number) => marks.find((m) => i >= m.start && i < m.end)
  const correcting = mode === 'correct'
  const range = editing && 'a' in editing ? editing : null
  const unit = (el: Node | null) => {
    const w = (el instanceof Element ? el : el?.parentElement)?.closest<HTMLElement>('[data-w]')
    return w ? Number(w.dataset.w) : null
  }
  return (
    <div
      className={`ad-aud-text ${correcting ? 'is-correcting' : ''}`}
      style={{ fontSize: `${17 * zoom}px`, lineHeight: `${30 * zoom}px` }}
      onClick={(e) => {
        if (correcting) return
        const w = unit(e.target as Node)
        if (w === null || !window.getSelection()?.isCollapsed) return // selecting text to copy is not a seek
        seek(view.words[w][1], true)
      }}
      onMouseUp={(e) => {
        if (!correcting || (e.target as HTMLElement).closest('input, button')) return
        const sel = window.getSelection()
        const x = sel && !sel.isCollapsed ? unit(sel.anchorNode) : unit(e.target as Node)
        const y = sel && !sel.isCollapsed ? unit(sel.focusNode) : x
        if (x === null || y === null) return
        const a = Math.min(x, y)
        const b = Math.min(Math.max(x, y) + 1, paragraphOf(view, a)[1]) // a correction stays in one paragraph
        sel?.removeAllRanges()
        setEditing({ a, b })
      }}
    >
      {view.paragraphs.map((p) => (
        <section key={p.first} className="ad-aud-para" data-speaker={p.speaker ?? undefined}>
          <header>
            {(p.speaker !== null || correcting || names[0]) && (
              <Speaker
                speaker={p.speaker ?? 0}
                name={names[p.speaker ?? 0]}
                editable={correcting}
                editing={!!editing && 'speaker' in editing && editing.speaker === (p.speaker ?? 0)}
                setEditing={setEditing}
                onName={onName}
              />
            )}
            <button type="button" className="ad-aud-time" onClick={() => seek(p.words[0][1], true)} title="Play from here">
              {clock(p.words[0][1])}
            </button>
          </header>
          <p>
            {p.words.map((w, j) => {
              const i = p.first + j
              if (range && i > range.a && i < range.b) return null // inside the open editor
              if (range && i === range.a) {
                const text = view.words.slice(range.a, range.b).map((x) => x[0]).join(' ')
                const edited = view.was.slice(range.a, range.b).some((x) => x !== null)
                return (
                  <span key={j}>
                    <WordEditor
                      text={text}
                      was={edited ? view.was.slice(range.a, range.b).map((x, k) => x ?? view.words[range.a + k][0]).join(' ') : null}
                      onSave={(t) => onWords(range.a, range.b, t)}
                      onCancel={() => setEditing(null)}
                      onRestore={() => onRestore(range.a, range.b)}
                    />{' '}
                  </span>
                )
              }
              const m = cited(i)
              const was = view.was[i]
              const unsure = was === null && w[3] < low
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
                    className={`${m ? 'ad-aud-hit' : ''} ${unsure ? 'ad-aud-low' : ''} ${was !== null ? 'ad-aud-edited' : ''} ${isFound ? 'ad-aud-found' : ''}`}
                    data-low={m?.low || undefined}
                    data-was={was ?? undefined} // the hover callout reads it: "edited · was “Harker”"
                    aria-description={was !== null ? `Corrected by you. The recogniser heard “${was}”` : undefined}
                    title={unsure ? `Low confidence (${Math.round(w[3] * 100)}%): the recogniser may have misheard this` : undefined}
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

/** Inline field over the words being corrected. Enter or leaving it saves, Escape cancels; empty removes them. */
function WordEditor({
  text,
  was,
  onSave,
  onCancel,
  onRestore,
}: {
  text: string
  was: string | null
  onSave: (text: string) => void
  onCancel: () => void
  onRestore: () => void
}) {
  const input = useRef<HTMLInputElement>(null)
  const done = useRef(false)
  const [value, setValue] = useState(text)
  useEffect(() => {
    input.current?.select()
  }, [])
  const finish = (save: boolean) => {
    if (done.current) return
    done.current = true
    if (save) onSave(value)
    else onCancel()
  }
  return (
    <span className="ad-aud-editor">
      <input
        ref={input}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          e.stopPropagation() // the viewer's space / arrow shortcuts are for playback
          if (e.key === 'Enter') finish(true)
          else if (e.key === 'Escape') finish(false)
        }}
        onBlur={() => finish(true)}
        size={Math.max(4, value.length + 1)}
        maxLength={200}
        aria-label={`Correct “${text}”`}
        placeholder="(remove)"
      />
      {was !== null && (
        <button
          type="button"
          className="ad-aud-restore"
          onMouseDown={(e) => e.preventDefault()} // keep focus: leaving the field would save it
          onClick={() => {
            done.current = true
            onRestore()
          }}
          title={`Restore what the recogniser heard: “${was}”`}
        >
          <Undo2 size={12} /> Restore
        </button>
      )}
    </span>
  )
}

/** A speaker's dot and name; in Correct mode a button that turns into a name field (empty restores "Speaker N"). */
function Speaker({
  speaker,
  name,
  editable,
  editing,
  setEditing,
  onName,
}: {
  speaker: number
  name: string | undefined
  editable: boolean
  editing: boolean
  setEditing: (e: Editing | null) => void
  onName: (speaker: number, name: string) => void
}) {
  const label = name || speakerName(speaker)
  const dot = <i style={{ background: `var(--spk-${speaker % 6})` }} />
  if (editing)
    return (
      <span className="ad-aud-speaker">
        {dot}
        <SpeakerField label={label} initial={name ?? ''} onDone={(v) => (v === null || v.trim() === (name ?? '') ? setEditing(null) : onName(speaker, v))} />
      </span>
    )
  if (!editable) return <span className="ad-aud-speaker">{dot}{label}</span>
  return (
    <button type="button" className="ad-aud-speaker is-editable" onClick={() => setEditing({ speaker })} title={`Name ${label}`}>
      {dot}
      {label}
    </button>
  )
}

function SpeakerField({ label, initial, onDone }: { label: string; initial: string; onDone: (value: string | null) => void }) {
  const [value, setValue] = useState(initial)
  const done = useRef(false)
  const finish = (v: string | null) => {
    if (done.current) return
    done.current = true
    onDone(v)
  }
  return (
    <input
      autoFocus
      className="ad-aud-name"
      value={value}
      onChange={(e) => setValue(e.target.value)}
      onKeyDown={(e) => {
        e.stopPropagation()
        if (e.key === 'Enter') finish(value)
        else if (e.key === 'Escape') finish(null)
      }}
      onBlur={() => finish(value)}
      maxLength={40}
      placeholder={label}
      aria-label={`Name for ${label}`}
    />
  )
}
