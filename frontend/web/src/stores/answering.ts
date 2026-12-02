import { create } from 'zustand'

/** The answer being written right now, so leaving its conversation can ask first. ChatPanel sets `stop` while an
 * answer streams; a switch made meanwhile waits in `pending` until the reader confirms or cancels. */
type AnsweringState = {
  stop: (() => void) | null
  pending: (() => void) | null
  setStop: (stop: (() => void) | null) => void
  /** Run `go` now, or hold it for confirmation while an answer streams. True when held. */
  guard: (go: () => void) => boolean
  confirm: () => void
  cancel: () => void
}

export const useAnswering = create<AnsweringState>((set, get) => ({
  stop: null,
  pending: null,
  setStop: (stop) => set({ stop }),
  guard: (go) => {
    if (!get().stop) return false
    set({ pending: go })
    return true
  },
  confirm: () => {
    const { stop, pending } = get()
    set({ stop: null, pending: null })
    stop?.()
    pending?.()
  },
  cancel: () => set({ pending: null }),
}))
