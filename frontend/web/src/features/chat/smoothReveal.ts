import { useEffect, useRef, useState } from 'react'

/**
 * Smooth streaming: models send text in bursts (a provider chunk can be a whole sentence, then nothing for a few
 * hundred ms), and painting each burst at once looks jerky. Instead the text on screen follows the text received at
 * a steady pace, one animation frame at a time: fast enough to drain a backlog in about a quarter of a second, never
 * slower than MIN_CPS, so it reads like typing and never falls far behind the model.
 *
 * Progress is kept per message id, so when the live answer hands over to the saved message (same id) the reveal
 * carries on where it was instead of snapping to the end. With reduced motion the text is shown as it arrives.
 */

const MIN_CPS = 90 // characters per second when nearly caught up
const DRAIN_S = 0.25 // a backlog is revealed in about this long
const progress = new Map<string, number>() // message id -> characters revealed, while still catching up

const reducedMotion = () => typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

/** How many of `total` characters to show now. `active`: this message is (or just was) streaming. */
export function useRevealed(id: string, total: number, active: boolean): number {
  const animate = (active || progress.has(id)) && !reducedMotion()
  const [shown, setShown] = useState(() => (animate ? Math.min(total, Math.floor(progress.get(id) ?? 0)) : total))
  const pos = useRef(shown)
  const target = useRef(total)
  useEffect(() => {
    target.current = total // read by the animation frame loop
  })

  useEffect(() => {
    if (!animate) return
    // Never go back: the saved message (same id) carries on from the live one's position.
    pos.current = Math.max(pos.current, progress.get(id) ?? 0)
    progress.set(id, pos.current)
    let frame = 0
    let last = performance.now()
    const tick = (t: number) => {
      const dt = Math.min(0.1, (t - last) / 1000) // a background tab resumes without a jump
      last = t
      const backlog = target.current - pos.current
      if (backlog > 0) {
        pos.current = Math.min(target.current, pos.current + Math.max(MIN_CPS, backlog / DRAIN_S) * dt)
        progress.set(id, pos.current)
        const n = Math.floor(pos.current)
        setShown((prev) => Math.max(prev, n))
      } else if (!active) {
        progress.delete(id) // caught up and finished: later renders show the full text directly
        setShown(target.current)
        return
      }
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [id, animate, active])

  return animate ? Math.min(shown, total) : total
}

/** Cut segments down to the first `n` characters (in order); a segment is `complete` once all of it is shown. */
export function revealSegments<T extends { text: string }>(segments: T[], n: number): (T & { complete: boolean })[] {
  let left = n
  return segments.map((s) => {
    const take = Math.max(0, Math.min(s.text.length, left))
    left -= s.text.length
    return { ...s, text: s.text.slice(0, take), complete: take === s.text.length }
  })
}
