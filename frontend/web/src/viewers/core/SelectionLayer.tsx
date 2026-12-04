import { useEffect, useRef, useState, type RefObject } from 'react'
import type { Rect } from '../../lib/api'
import { useSelection, type Picked } from '../../features/selection/store'
import { cropJpeg, normalise, textIn } from './area'
import type { ViewerHandle } from './contract'

const DRAG_START = 6 // px the pointer moves before a press becomes a drawn area
const MIN_AREA = 14 // px: smaller areas are treated as a click
const MAX_TEXT = 4000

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
 * slide, image or video frame. Format-free: each viewer maps an area through `areaSurface` / `captureArea`. */
export function SelectionLayer({ root, handle }: { root: RefObject<HTMLElement | null>; handle: RefObject<ViewerHandle | null> }) {
  const [band, setBand] = useState<DOMRect | null>(null)
  const drag = useRef<{ surface: HTMLElement; x: number; y: number; started: boolean } | null>(null)
  const pin = usePin()
  const offer = useSelection((s) => s.offer)
  const attached = useSelection((s) => s.attached)

  // What stays outlined: the offered selection, else the one on the composer.
  const shown = offer?.picked ?? attached
  useEffect(() => {
    pin.show(shown ? pins.get(shown) : undefined)
  }, [shown]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => pin.clear(), []) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const el = root.current
    if (!el) return
    const { offerAt, dismiss } = useSelection.getState()

    const bounded = (d: NonNullable<typeof drag.current>, x: number, y: number) => {
      const s = d.surface.getBoundingClientRect()
      const cx = (v: number) => Math.min(s.right, Math.max(s.left, v))
      const cy = (v: number) => Math.min(s.bottom, Math.max(s.top, v))
      const [x0, x1] = [cx(Math.min(d.x, x)), cx(Math.max(d.x, x))]
      const [y0, y1] = [cy(Math.min(d.y, y)), cy(Math.max(d.y, y))]
      return new DOMRect(x0, y0, x1 - x0, y1 - y0)
    }

    const down = (e: PointerEvent) => {
      if (e.button !== 0 || e.pointerType === 'touch' || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return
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
        if (area.width >= MIN_AREA && area.height >= MIN_AREA) offerArea(d.surface, area, e.clientX, e.clientY)
        return
      }
      if (!d) window.setTimeout(() => offerText(e.clientX, e.clientY), 0) // after the browser settles the selection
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
    // A selection that collapses (a click elsewhere) takes back its button; drawn areas stay until dismissed.
    const change = () => {
      const o = useSelection.getState().offer
      const sel = window.getSelection()
      if (o && !o.picked.location && !pins.get(o.picked)?.surface && (!sel || sel.isCollapsed) && !drag.current) {
        if (document.activeElement?.closest('[data-ask-offer]')) return
        dismiss()
      }
    }

    el.addEventListener('pointerdown', down, true)
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    el.addEventListener('keyup', key)
    document.addEventListener('selectionchange', change)
    return () => {
      el.removeEventListener('pointerdown', down, true)
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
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
