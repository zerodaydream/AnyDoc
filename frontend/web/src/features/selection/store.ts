import { create } from 'zustand'
import type { SourceLocation } from '../../lib/api'
import type { Plan } from '../../lib/auth'

/** What the reader selected in the viewer: text, and for a drawn area its picture (base64 JPEG) and location. */
export type Picked = { text: string; label: string; image?: string; location?: SourceLocation }

type SelectionState = {
  offer: { picked: Picked; x: number; y: number } | null // the floating "Ask about this" button, at the pointer
  attached: Picked | null // on the composer, sent with the next question
  focus: number // bumped to focus the composer
  drawing: boolean // touch: the next one-finger drag draws an area instead of scrolling (one area, then off)
  setDrawing: (on: boolean) => void
  offerAt: (picked: Picked, x: number, y: number) => void
  dismiss: () => void
  attach: () => void
  clear: () => void
}

/** The selection being asked about. One at a time: a new one replaces the last. */
export const useSelection = create<SelectionState>((set, get) => ({
  offer: null,
  attached: null,
  focus: 0,
  drawing: false,
  setDrawing: (on) => set({ drawing: on }),
  offerAt: (picked, x, y) => set({ offer: { picked, x, y } }),
  dismiss: () => set({ offer: null }),
  attach: () => {
    const o = get().offer
    if (o) set({ attached: o.picked, offer: null, focus: get().focus + 1 })
  },
  clear: () => set({ attached: null, offer: null }),
}))

/** The selection as the API takes it (backend/answering/selection.py). */
export const selectionBody = (p: Picked) => ({
  text: p.text.slice(0, 4000),
  label: p.label.slice(0, 80),
  ...(p.image ? { image: p.image } : {}),
  ...(p.location ? { location: p.location } : {}),
})

/** The saved form shown on a question: label, a snippet, whether it was an area. */
export type SavedSelection = { label: string; text: string; area: boolean }
export const savedOf = (p: Picked): SavedSelection => ({ label: p.label, text: p.text.replace(/\s+/g, ' ').slice(0, 300), area: !!p.location })

/** Whether this account may ask about a selection (Pro; no plans = everything allowed). */
export const canAskSelection = (plan: Plan | null) => plan === null || plan.limits.ask_selection === true
