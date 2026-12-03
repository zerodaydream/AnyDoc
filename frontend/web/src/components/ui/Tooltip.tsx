import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

/**
 * Soft tooltip (portal, so scroll containers can't clip it): a small label below buttons, or beside an element with
 * `side="right"` (the sidebar). Opens after a short hover/focus delay, only when `when()` is true; stays on screen.
 */
/** Where the tip points: the wrapped element (a `contents` wrapper has no box of its own). */
const rectOf = (el: HTMLElement) => (el.firstElementChild ?? el).getBoundingClientRect()

export function Tooltip({
  content,
  children,
  when = () => true,
  delay = 380,
  side = 'bottom',
  className = 'block',
  compact = false,
}: {
  content: ReactNode
  children: ReactNode
  when?: () => boolean
  delay?: number
  side?: 'bottom' | 'right'
  className?: string // "contents" keeps the wrapper out of layout (buttons placed absolutely)
  compact?: boolean // a one-line hint beside small text (a message's date): smaller and closer
}) {
  const anchor = useRef<HTMLSpanElement>(null)
  const tip = useRef<HTMLDivElement>(null)
  const timer = useRef<number | undefined>(undefined)
  const [pos, setPos] = useState<{ left: number; top: number; up?: boolean } | null>(null)

  const clicked = useRef(false) // a click closes the tip until the pointer leaves: it would cover what the click shows
  const show = () => {
    if (clicked.current) return
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      const el = anchor.current
      if (!el || !when()) return
      const r = rectOf(el)
      setPos(side === 'right' ? { left: r.right + (compact ? 6 : 10), top: r.top + r.height / 2 } : { left: r.left + r.width / 2, top: r.bottom + 8 })
    }, delay)
  }
  const hide = () => {
    window.clearTimeout(timer.current)
    setPos(null)
  }

  // Below a button: centre on it, then keep the whole tip inside the window (shift sideways, or flip above).
  useLayoutEffect(() => {
    const box = tip.current
    const el = anchor.current
    if (!pos || side !== 'bottom' || !box || !el) return
    const w = box.offsetWidth
    const h = box.offsetHeight
    const left = Math.min(Math.max(pos.left, 8 + w / 2), window.innerWidth - 8 - w / 2)
    const up = pos.top + h > window.innerHeight - 8
    const top = up ? rectOf(el).top - 8 - h : pos.top
    if (left !== pos.left || top !== pos.top) setPos({ left, top, up })
  }, [pos, side])

  useEffect(() => {
    if (!pos) return
    window.addEventListener('scroll', hide, true) // any scroll moves the anchor: close instead of drifting
    return () => window.removeEventListener('scroll', hide, true)
  }, [pos])
  useEffect(() => () => window.clearTimeout(timer.current), [])

  return (
    <span
      ref={anchor}
      className={className}
      onMouseEnter={show}
      onMouseLeave={() => {
        clicked.current = false
        hide()
      }}
      onPointerDown={() => {
        clicked.current = true
        hide()
      }}
      onFocus={show}
      onBlur={hide}
    >
      {children}
      {pos &&
        createPortal(
          // Outer box centres on the anchor; the inner box animates (both use `translate`, so they can't share).
          <div
            ref={tip}
            role="tooltip"
            style={{ left: pos.left, top: pos.top }}
            className={`pointer-events-none fixed z-[90] ${side === 'right' ? '-translate-y-1/2' : '-translate-x-1/2'}`}
          >
            {side === 'right' ? (
              <div
                className={
                  compact
                    ? 'ad-tip whitespace-nowrap rounded-md border border-line bg-surface px-2 py-1 text-[0.75rem] leading-4 text-fg shadow-[0_4px_12px_rgb(0_0_0/0.18)]'
                    : 'ad-tip max-w-[300px] rounded-xl border border-line bg-surface px-3.5 py-2.5 text-[0.8438rem] leading-5 text-fg shadow-[0_8px_24px_rgb(0_0_0/0.28)]'
                }
              >
                {content}
              </div>
            ) : (
              <div
                className={`${pos.up ? 'ad-tip-up' : 'ad-tip-down'} max-w-[260px] whitespace-nowrap rounded-lg border border-line bg-surface px-2.5 py-1.5 text-[0.7812rem] leading-[1.125rem] text-fg shadow-[0_6px_18px_rgb(0_0_0/0.22)]`}
              >
                {content}
              </div>
            )}
          </div>,
          document.body,
        )}
    </span>
  )
}
