import { useEffect, useRef, useState } from 'react'

/**
 * Smooth streaming at reading pace: models send text in bursts (a whole sentence, then nothing for a few hundred ms)
 * and far faster than anyone reads. The text on screen follows the text received at a pace the eye can follow: about
 * 12 words a second, speeding up gently (to at most MAX_CPS) only when the model is far ahead, so a long answer never
 * lags by more than a few seconds. Text is revealed a whole word at a time and each new word fades in (`Words`).
 *
 * Progress is kept per message id, so when the live answer hands over to the saved message (same id) the reveal
 * carries on where it was instead of snapping to the end. With reduced motion the text is shown as it arrives.
 */

const MIN_CPS = 60 // characters per second (~12 words) when nearly caught up: a comfortable reading pace
const DRAIN_S = 4 // a backlog is worked off over about this long...
const MAX_CPS = 180 // ...but never faster than this, so it stays readable
const progress = new Map<string, number>() // message id -> characters revealed, while still catching up

const reducedMotion = () => typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

/** How many of `total` characters to show now. `live`: the answer being received in this session (revealed from its
 * start, even if it arrived whole); `receiving`: more text may still come. */
export function useRevealed(id: string, total: number, live: boolean, receiving = live): number {
  const animate = (live || progress.has(id)) && !reducedMotion()
  const [shown, setShown] = useState(() => (animate ? Math.min(total, Math.floor(progress.get(id) ?? 0)) : total))
  const pos = useRef(shown)
  const target = useRef(total)
  useEffect(() => {
    target.current = total // read by the animation frame loop
  })
  const behind = total > shown

  useEffect(() => {
    if (!animate) return
    // Never go back: the saved message (same id) carries on from the live one's position.
    pos.current = Math.max(pos.current, progress.get(id) ?? 0)
    progress.set(id, pos.current)
    let frame = 0
    let last: number | null = null
    const tick = (t: number) => {
      // Time from the frame clock only (performance.now() may use another origin); a background tab resumes
      // without a jump, and a first frame or a clock hiccup never moves the text backwards.
      const dt = last === null ? 1 / 60 : Math.max(0, Math.min(0.1, (t - last) / 1000))
      last = t
      const backlog = target.current - pos.current
      if (backlog < 0) {
        // The text got shorter (the server re-asked the model, or Stop kept only verified sentences): follow it down,
        // so new text streams in from there instead of appearing in one burst up to the old position.
        pos.current = target.current
        progress.set(id, pos.current)
        setShown(target.current)
      } else if (backlog > 0) {
        pos.current = Math.min(target.current, pos.current + Math.min(MAX_CPS, Math.max(MIN_CPS, backlog / DRAIN_S)) * dt)
        progress.set(id, pos.current)
        const n = Math.floor(pos.current)
        setShown((prev) => Math.max(prev, n))
      } else if (!receiving) {
        progress.delete(id) // caught up and finished: later renders show the full text directly
        setShown(target.current)
        return
      }
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
    // `behind` restarts a loop that stopped once caught up: a held-back answer (target 0) whose text is released
    // after the stream ended would otherwise never be revealed.
  }, [id, animate, receiving, behind])

  return animate ? Math.min(shown, total) : total
}

/** Cut segments down to the first `n` characters (in order), ending on a whole word: a word appears only once all of
 * it is revealed. A segment is `complete` once all of it is shown. */
export function revealSegments<T extends { text: string }>(segments: T[], n: number): (T & { complete: boolean })[] {
  let left = n
  return segments.map((s) => {
    let take = Math.max(0, Math.min(s.text.length, left))
    left -= s.text.length
    // Whole words only: back up to just after the last whitespace of any kind (a newline too). Searching for ' ' alone
    // jumped back past text already shown after a newline, and those words vanished and faded in again.
    if (take < s.text.length && !/\s/.test(s.text[take] ?? '')) {
      while (take > 0 && !/\s/.test(s.text[take - 1])) take--
    }
    return { ...s, text: s.text.slice(0, take), complete: take === s.text.length }
  })
}
