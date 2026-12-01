import { useQuery } from '@tanstack/react-query'
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { api } from '../../lib/api'

const HOLD_MS = 2600
const OUT_MS = 950 // a 10-letter word has rolled away by then: 9 × 30 ms stagger + 640 ms (.ad-fw-out in index.css)
const reduceMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false

/** Rotating headline word: "document", then each enabled format's label, rolled in letter by letter. */
export function FormatWord() {
  const formats = useQuery({ queryKey: ['formats'], queryFn: api.formats, staleTime: Infinity })
  // "Word (.docx)" → "Word". Multi-word labels ("plain text", "JSON Lines") read badly after "Ask your" and repeat a
  // sibling format, so only one-word labels rotate.
  const labels = (formats.data ?? []).map((f) => f.label.replace(/\s*\(.*\)$/, '')).filter((l) => !l.includes(' '))
  const words = ['Document', ...new Set(labels)]

  // `prev` is set in the same update as the new word, so the outgoing word never misses a frame.
  const [{ i, prev }, setTurn] = useState<{ i: number; prev: string | null }>({ i: 0, prev: null })
  const word = words[i % words.length]

  useEffect(() => {
    if (words.length < 2 || reduceMotion()) return
    const t = window.setInterval(() => setTurn((s) => ({ i: s.i + 1, prev: words[s.i % words.length] })), HOLD_MS)
    return () => window.clearInterval(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- restart only when the list itself changes
  }, [words.join()])

  useEffect(() => {
    if (!prev) return
    const t = window.setTimeout(() => setTurn((s) => ({ ...s, prev: null })), OUT_MS)
    return () => window.clearTimeout(t)
  }, [prev, i])

  // The slot stays wide enough for the outgoing word until it has left, then eases to the new word's width, so the
  // full stop never overlaps a letter and glides instead of jumping.
  const sizer = useRef<HTMLSpanElement>(null)
  const [w, setW] = useState<{ now?: number; before?: number }>({})
  useLayoutEffect(() => {
    const el = sizer.current
    if (!el) return
    const measure = () => setW((s) => (s.now === el.offsetWidth ? s : { before: s.now, now: el.offsetWidth }))
    measure()
    // Re-measure when the web font arrives: the first measurement may use the fallback face.
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [word])
  const width = prev && w.before && w.now ? Math.max(w.before, w.now) : w.now

  return (
    <>
      <span className="sr-only">document</span>
      <span aria-hidden className="ad-fw" style={{ width }}>
        <span ref={sizer} className="ad-fw-sizer">
          {word}
        </span>
        {prev && (
          <span key={`out-${i}`} className="ad-fw-word ad-fw-out text-accent">
            <Letters text={prev} />
          </span>
        )}
        <span key={`in-${i}`} className={`ad-fw-word text-accent${i > 0 ? ' ad-fw-in' : ''}`}>
          <Letters text={word} />
        </span>
      </span>
    </>
  )
}

/** One span per letter, each carrying its index so the roll can stagger. */
function Letters({ text }: { text: string }) {
  return [...text].map((ch, i) => (
    <span key={i} className="ad-fw-ch" style={{ '--i': i } as CSSProperties}>
      {ch}
    </span>
  ))
}
