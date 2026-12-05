import { ArrowRight, Lock, ScanSearch, TextQuote } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useUi } from '../../stores/ui'
import { usePlan, usePlansDialog } from '../plans/plan'
import { canAskSelection, useSelection } from './store'

const GAP = 12 // px between the pointer and the button
const EDGE = 8

/** The floating "Ask about this" button, by the pointer, after a selection in the viewer. Enter takes it too. */
export function AskSelectionButton() {
  const offer = useSelection((s) => s.offer)
  const { attach, dismiss } = useSelection.getState()
  const allowed = canAskSelection(usePlan())
  const showPlans = usePlansDialog((s) => s.show)
  const setMobileTab = useUi((s) => s.setMobileTab)
  const btn = useRef<HTMLButtonElement>(null)
  const [pos, setPos] = useState<{ left: number; top: number; below: boolean } | null>(null)

  // Beside the pointer, kept on screen; above it when there's no room below.
  useLayoutEffect(() => {
    if (!offer || !btn.current) return setPos(null)
    const { width, height } = btn.current.getBoundingClientRect()
    const below = offer.y + GAP + height + EDGE < window.innerHeight
    setPos({
      left: Math.min(window.innerWidth - width - EDGE, Math.max(EDGE, offer.x - width / 2)),
      top: below ? offer.y + GAP : offer.y - GAP - height,
      below,
    })
  }, [offer])

  const take = () => {
    if (!allowed) {
      dismiss()
      showPlans()
      return
    }
    window.getSelection()?.removeAllRanges()
    attach()
    setMobileTab('chat')
  }

  useEffect(() => {
    if (!offer) return
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest?.('input, textarea, [contenteditable="true"]')) return
      if (e.key === 'Escape') dismiss()
      else if (e.key === 'Enter') {
        e.preventDefault()
        take()
      } else return
      e.stopPropagation()
    }
    // Only a real width change moves things: phones fire resize whenever the address bar hides on scroll.
    const width = window.innerWidth
    const away = () => {
      if (window.innerWidth !== width) dismiss()
    }
    window.addEventListener('keydown', onKey, true)
    window.addEventListener('resize', away)
    return () => {
      window.removeEventListener('keydown', onKey, true)
      window.removeEventListener('resize', away)
    }
  })

  if (!offer) return null
  const area = !!offer.picked.location || (!offer.picked.text && !!offer.picked.image)
  const Icon = area ? ScanSearch : TextQuote
  return createPortal(
    <button
      ref={btn}
      key={`${offer.x}:${offer.y}`}
      type="button"
      data-ask-offer
      data-below={pos?.below ?? true}
      onMouseDown={(e) => e.preventDefault()} // keep the text selected while the button is pressed
      onClick={take}
      aria-label={allowed ? 'Ask about this selection' : 'Ask about this selection, a Pro feature'}
      className="ad-ask-pop group fixed z-50 flex h-9 items-center gap-2 rounded-full border border-line bg-bg pl-2 pr-3 text-[0.8125rem] font-medium text-fg shadow-[0_10px_30px_-10px_rgb(0_0_0/0.55),0_2px_6px_-2px_rgb(0_0_0/0.25)] hover:border-accent/60"
      style={pos ? { left: pos.left, top: pos.top } : { left: -9999, top: -9999 }}
    >
      <span className="grid size-6 place-items-center rounded-full bg-accent/15 text-accent">
        <Icon size={14} aria-hidden />
      </span>
      Ask about this
      {allowed ? (
        <ArrowRight size={14} aria-hidden className="-ml-0.5 text-muted transition-transform duration-200 group-hover:translate-x-0.5 group-hover:text-accent" />
      ) : (
        <span className="ml-0.5 inline-flex items-center gap-1 rounded-full border border-accent/50 px-1.5 py-px text-[0.6875rem] font-semibold text-accent">
          <Lock size={10} aria-hidden />
          Pro
        </span>
      )}
    </button>,
    document.body,
  )
}
