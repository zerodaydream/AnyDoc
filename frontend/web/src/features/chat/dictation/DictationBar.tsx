import { Check, Loader2, Mic, X } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Tooltip } from '../../../components/ui/Tooltip'
import { Words } from '../Words'
import type { DictationPhase } from './useDictation'

const BAR = 2 // px
const GAP = 2
const PITCH = BAR + GAP
const STEP_MS = 50 // a new bar this often; between steps every bar glides left, so the scroll never jumps
const FADE = 0.18 // share of the width over which the oldest bars fade out

/** Loudness of the last few seconds, newest at the right. The level rises fast and falls slowly (like a VU meter),
 * the newest bar follows the voice every frame, and silence sits flat under a small noise floor. */
function Waveform({ analyser, frozen }: { analyser: AnalyserNode | null; frozen: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const el = canvas.current
    const g = el?.getContext('2d')
    if (!el || !g || frozen) return // frozen: the last frame stays while the canvas fades out
    const color = getComputedStyle(el).color
    const levels: number[] = []
    const samples = new Float32Array(analyser?.fftSize ?? 1024)
    let env = 0
    let frame = 0
    let last = performance.now()
    const draw = (now: number) => {
      frame = requestAnimationFrame(draw)
      const dpr = window.devicePixelRatio || 1
      const w = el.clientWidth
      const h = el.clientHeight
      if (el.width !== Math.round(w * dpr) || el.height !== Math.round(h * dpr)) {
        el.width = Math.round(w * dpr)
        el.height = Math.round(h * dpr)
      }
      let target = 0
      if (analyser) {
        analyser.getFloatTimeDomainData(samples)
        let sum = 0
        for (const v of samples) sum += v * v
        target = Math.min(1, Math.max(0, Math.sqrt(Math.sqrt(sum / samples.length)) * 2.4 - 0.1))
      }
      env += (target - env) * (target > env ? 0.45 : 0.12)
      while (now - last >= STEP_MS) {
        last += STEP_MS
        levels.push(env)
      }
      const fit = Math.ceil(w / PITCH) + 2
      if (levels.length > fit) levels.splice(0, levels.length - fit)
      const glide = ((now - last) / STEP_MS) * PITCH
      g.setTransform(dpr, 0, 0, dpr, 0, 0)
      g.clearRect(0, 0, w, h)
      g.fillStyle = color
      const n = levels.length
      for (let i = 0; i < n; i++) {
        const x = w - (n - i) * PITCH - glide + PITCH
        if (x > w - BAR || x < -BAR) continue
        const level = i === n - 1 ? env : levels[i]
        const bh = Math.max(2, level * (h - 2))
        g.globalAlpha = Math.min(1, x / (w * FADE))
        g.beginPath()
        g.roundRect(x, (h - bh) / 2, BAR, bh, 1)
        g.fill()
      }
      g.globalAlpha = 1
    }
    frame = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(frame)
  }, [analyser, frozen])
  return (
    <canvas
      ref={canvas}
      aria-hidden
      className={`h-7 min-w-0 flex-1 text-fg/70 transition-opacity duration-300 motion-reduce:transition-none ${frozen ? 'opacity-0' : ''}`}
    />
  )
}

function Clock({ since }: { since: number }) {
  const [now, setNow] = useState(() => performance.now())
  useEffect(() => {
    const t = setInterval(() => setNow(performance.now()), 250)
    return () => clearInterval(t)
  }, [])
  const s = Math.max(0, Math.floor((now - since) / 1000))
  return <span className="text-[0.75rem] tabular-nums text-muted">{`${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`}</span>
}

/** The composer's bottom row while dictating: waveform, elapsed time, cancel and stop. */
export function DictationBar({
  phase,
  analyser,
  startedAt,
  onCancel,
  onStop,
}: {
  phase: DictationPhase
  analyser: AnalyserNode | null
  startedAt: number
  onCancel: () => void
  onStop: () => void
}) {
  const finishing = phase === 'finishing'
  return (
    <div className="flex w-full items-center gap-2" role="group" aria-label="Dictation">
      <Waveform analyser={analyser} frozen={finishing} />
      {phase === 'live' && <Clock since={startedAt} />}
      <Tooltip content="Cancel Dictation" className="shrink-0">
        <button
          type="button"
          onClick={onCancel}
          aria-label="Cancel Dictation"
          className="grid size-8 place-items-center rounded-lg text-muted hover:bg-line hover:text-fg"
        >
          <X size={17} />
        </button>
      </Tooltip>
      <Tooltip content="Confirm Dictation" className="shrink-0">
        <button
          type="button"
          onClick={onStop}
          disabled={phase !== 'live'}
          aria-label="Confirm Dictation"
          className="grid size-8 place-items-center rounded-lg bg-accent text-on-accent hover:bg-accent-strong disabled:opacity-70"
        >
          {finishing || phase === 'starting' ? <Loader2 size={16} className="animate-spin motion-reduce:animate-none" /> : <Check size={17} strokeWidth={2.25} />}
        </button>
      </Tooltip>
    </div>
  )
}

/** Starts dictation; sits beside the send button. */
export function MicButton({ onClick, disabled }: { onClick: () => void; disabled?: boolean }) {
  return (
    <Tooltip content="Dictate" className="shrink-0">
      <button
        type="button"
        onClick={onClick}
        disabled={disabled}
        aria-label="Dictate"
        className="grid size-8 place-items-center rounded-lg text-muted hover:bg-line hover:text-fg disabled:opacity-50"
      >
        <Mic size={17} />
      </button>
    </Tooltip>
  )
}

/** The composer's text while dictating: what was typed stays still, spoken words fade in as they arrive (like a
 * streamed answer), and a word the recogniser revises fades in again. Matches the textarea it stands in for. */
export function DictationText({ base, spoken }: { base: string; spoken: string }) {
  const box = useRef<HTMLDivElement>(null)
  const lead = spoken && base.trim() ? `${base.replace(/\s*$/, ' ')}` : spoken ? '' : base
  useLayoutEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight // keep the newest words in view
  }, [spoken])
  return (
    <div
      ref={box}
      aria-live="polite"
      aria-label="Dictated text"
      className="block max-h-48 min-h-7 w-full overflow-y-auto whitespace-pre-wrap break-words px-1 text-[0.9375rem] leading-6 text-fg"
    >
      {lead || spoken ? (
        <Words text={lead + spoken} animate refade stillBefore={lead.length} />
      ) : (
        <span className="text-muted">Listening…</span>
      )}
    </div>
  )
}

