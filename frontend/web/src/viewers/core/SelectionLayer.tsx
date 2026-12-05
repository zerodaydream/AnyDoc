import { useEffect, useRef, useState, type RefObject } from 'react'
import type { Rect } from '../../lib/api'
import { useSelection, type Picked } from '../../features/selection/store'
import { cropJpeg, normalise, textIn } from './area'
import type { ViewerHandle } from './contract'

const DRAG_START = 6 // px the pointer moves before a press becomes a drawn area
const MIN_AREA = 14 // px: smaller areas are treated as a click
const MAX_TEXT = 4000
const TOUCH_SETTLE_MS = 450 // phones: offer once the native selection handles stop moving

type Pin = { surface?: HTMLElement; box?: Rect; range?: Range }
const pins = new WeakMap<Picked, Pin>()

const hasHighlights = () => typeof CSS !== 'undefined' && 'highlights' in CSS && typeof Highlight !== 'undefined'

/** Keeps the selection being asked about visible after the browser's own selection goes: an outlined area on its
 * page, or a CSS highlight over selected text. One at a time. */
function usePin() {
  const node = useRef<HTMLDivElement | null>(null)
  const clear = () => {
    node.current?.remove()
    node.current = null
    if (hasHighlights()) CSS.highlights.delete('ad-ask')
  }
  const show = (pin: Pin | undefined) => {
    clear()
    if (pin?.range && hasHighlights()) CSS.highlights.set('ad-ask', new Highlight(pin.range))
    if (pin?.surface && pin.box) {
      const [x0, y0, x1, y1] = pin.box
      const el = document.createElement('div')
      el.className = 'ad-ask-area'
      Object.assign(el.style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%` })
      if (getComputedStyle(pin.surface).position === 'static') pin.surface.style.position = 'relative'
      pin.surface.appendChild(el)
      node.current = el
    }
  }
  return { show, clear }
}

/** Turns a drag in the viewer into a selection to ask about: selected text anywhere, or an area drawn over a page,
 * slide, image or video frame. Format-free: each viewer maps an area through `areaSurface` / `captureArea`. On touch a
 * drag scrolls, so an area is drawn only in drawing mode (the toolbar's "Select area"), and text is offered once the
 * phone's own selection settles. */
export function SelectionLayer({ root, handle }: { root: RefObject<HTMLElement | null>; handle: RefObject<ViewerHandle | null> }) {
  const [band, setBand] = useState<DOMRect | null>(null)
  const drag = useRef<{ surface: HTMLElement; x: number; y: number; started: boolean } | null>(null)
  const pin = usePin()
  const offer = useSelection((s) => s.offer)
  const attached = useSelection((s) => s.attached)
  const drawing = useSelection((s) => s.drawing)

  // Drawing mode: nothing in the viewer scrolls, zooms or selects text under the finger (index.css .ad-drawing).
  useEffect(() => {
    const el = root.current
    el?.classList.toggle('ad-drawing', drawing)
    return () => el?.classList.remove('ad-drawing')
  }, [drawing, root])
  useEffect(() => () => useSelection.getState().setDrawing(false), [])

  // What stays outlined: the offered selection, else the one on the composer.
  const shown = offer?.picked ?? attached
  useEffect(() => {
    pin.show(shown ? pins.get(shown) : undefined)
  }, [shown]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => pin.clear(), []) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const el = root.current
    if (!el) return
    const { offerAt, dismiss, setDrawing } = useSelection.getState()
    let touched = false // the last press was a finger: text selections are offered when they settle
    let settle = 0
    // A finger on the Ask button: phones clear the text selection on touch, before the tap becomes a click, so that
    // collapse must not take the button away. Held a moment past the lift, until the click lands.
    let pressing = false
    let release = 0
    const press = (e: PointerEvent) => {
      if (!(e.target as Element | null)?.closest?.('[data-ask-offer]')) return awayFromArea(e)
      window.clearTimeout(release)
      pressing = true
    }
    // A press anywhere outside the offered area (and off its button) takes the area's offer back.
    const awayFromArea = (e: PointerEvent) => {
      const o = useSelection.getState().offer
      const pin = o && pins.get(o.picked)
      if (!pin?.surface || !pin.box) return
      const s = pin.surface.getBoundingClientRect()
      const [x0, y0, x1, y1] = pin.box
      const inside =
        e.clientX >= s.left + x0 * s.width &&
        e.clientX <= s.left + x1 * s.width &&
        e.clientY >= s.top + y0 * s.height &&
        e.clientY <= s.top + y1 * s.height
      if (!inside) dismiss()
    }
    const lift = () => {
      if (pressing) release = window.setTimeout(() => (pressing = false), 400)
    }

    const bounded = (d: NonNullable<typeof drag.current>, x: number, y: number) => {
      const s = d.surface.getBoundingClientRect()
      const cx = (v: number) => Math.min(s.right, Math.max(s.left, v))
      const cy = (v: number) => Math.min(s.bottom, Math.max(s.top, v))
      const [x0, x1] = [cx(Math.min(d.x, x)), cx(Math.max(d.x, x))]
      const [y0, y1] = [cy(Math.min(d.y, y)), cy(Math.max(d.y, y))]
      return new DOMRect(x0, y0, x1 - x0, y1 - y0)
    }

    const down = (e: PointerEvent) => {
      touched = e.pointerType === 'touch'
      if (e.button !== 0 || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return
      if (touched && !useSelection.getState().drawing) return // a finger drag scrolls
      const t = e.target as Element
      if (t.closest('button, a, input, textarea, select, [role="slider"], [contenteditable="true"]')) return
      const surface = handle.current?.areaSurface?.(t)
      if (!surface) return
      e.preventDefault() // no text selection or image drag: this press may draw an area
      window.getSelection()?.removeAllRanges()
      drag.current = { surface, x: e.clientX, y: e.clientY, started: false }
    }
    const move = (e: PointerEvent) => {
      const d = drag.current
      if (!d) return
      if (!d.started && Math.hypot(e.clientX - d.x, e.clientY - d.y) < DRAG_START) return
      if (!d.started) dismiss()
      d.started = true
      setBand(bounded(d, e.clientX, e.clientY))
    }
    const up = (e: PointerEvent) => {
      const d = drag.current
      drag.current = null
      if (d?.started) {
        setBand(null)
        // The press was a drag, not a click: keep it from playing a video or turning a slide.
        const eat = (c: MouseEvent) => {
          c.stopPropagation()
          c.preventDefault()
        }
        window.addEventListener('click', eat, { capture: true, once: true })
        window.setTimeout(() => window.removeEventListener('click', eat, { capture: true }), 0)
        const area = bounded(d, e.clientX, e.clientY)
        if (area.width >= MIN_AREA && area.height >= MIN_AREA) {
          offerArea(d.surface, area, e.clientX, e.clientY)
          if (e.pointerType === 'touch') setDrawing(false) // one area, then the finger scrolls again
        }
        return
      }
      if (!d && e.pointerType !== 'touch') window.setTimeout(() => offerText(e.clientX, e.clientY), 0) // after the browser settles the selection
    }
    const cancel = () => {
      drag.current = null
      setBand(null)
    }
    const offerArea = (surface: HTMLElement, area: DOMRect, x: number, y: number) => {
      const box = normalise(surface, area)
      const cap = handle.current?.captureArea?.(surface, box) ?? null
      const text = textIn(surface, area).slice(0, MAX_TEXT)
      const image = cap?.source && cap.crop ? cropJpeg(cap.source, cap.crop, cap.turn) : undefined
      if (!text && !(image && cap)) return
      const picked: Picked = { text, label: cap?.label ?? '', image, location: image ? cap?.location : undefined }
      pins.set(picked, { surface, box })
      offerAt(picked, x, y)
    }

    const offerText = (x: number, y: number) => {
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed || !sel.rangeCount) return
      const range = sel.getRangeAt(0)
      if (!el.contains(range.commonAncestorContainer)) return
      const text = sel.toString().replace(/[ \t]+/g, ' ').trim()
      if (text.length < 2) return
      const picked: Picked = { text: text.slice(0, MAX_TEXT), label: handle.current?.selectionLabel?.(range.startContainer) ?? '' }
      pins.set(picked, { range: range.cloneRange() })
      offerAt(picked, x, y)
    }

    // Selecting with the keyboard (Shift + arrows): offer at the end of the selection.
    const key = (e: KeyboardEvent) => {
      if (!e.shiftKey || !e.key.startsWith('Arrow')) return
      const sel = window.getSelection()
      const r = sel?.rangeCount ? sel.getRangeAt(0).getBoundingClientRect() : null
      if (r) offerText(r.right, r.bottom)
    }
    // A selection that collapses (a click elsewhere) takes back its button; a drawn area goes on a press outside it.
    // On touch there is no pointerup after the handles move, so a selection is offered once it stops changing,
    // below it (the phone's own Copy menu sits above).
    const change = () => {
      const o = useSelection.getState().offer
      const sel = window.getSelection()
      window.clearTimeout(settle)
      if (touched && sel && !sel.isCollapsed && sel.rangeCount) {
        settle = window.setTimeout(() => {
          const r = sel.rangeCount ? sel.getRangeAt(0).getBoundingClientRect() : null
          if (r) offerText(r.left + r.width / 2, r.bottom)
        }, TOUCH_SETTLE_MS)
      }
      if (o && !o.picked.location && !pins.get(o.picked)?.surface && (!sel || sel.isCollapsed) && !drag.current) {
        if (pressing || document.activeElement?.closest('[data-ask-offer]')) return
        dismiss()
      }
    }

    el.addEventListener('pointerdown', down, true)
    document.addEventListener('pointerdown', press, true)
    window.addEventListener('pointerup', lift)
    window.addEventListener('pointercancel', lift)
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', cancel)
    el.addEventListener('keyup', key)
    document.addEventListener('selectionchange', change)
    return () => {
      el.removeEventListener('pointerdown', down, true)
      document.removeEventListener('pointerdown', press, true)
      window.removeEventListener('pointerup', lift)
      window.removeEventListener('pointercancel', lift)
      window.clearTimeout(release)
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', cancel)
      window.clearTimeout(settle)
      el.removeEventListener('keyup', key)
      document.removeEventListener('selectionchange', change)
    }
  }, [root, handle])

  if (!band) return null
  return (
    <div
      className="ad-marquee"
      aria-hidden
      style={{ left: band.left, top: band.top, width: band.width, height: band.height }}
    />
  )
}
