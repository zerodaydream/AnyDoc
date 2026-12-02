import { create } from 'zustand'

/** Whether the "Shared links" manager is open (from the toast or the sidebar). */
export const useSharedLinks = create<{ open: boolean; show: () => void; hide: () => void }>((set) => ({
  open: false,
  show: () => set({ open: true }),
  hide: () => set({ open: false }),
}))

const DATE = new Intl.DateTimeFormat('en-US', { month: 'long', day: 'numeric', year: 'numeric' })
export const longDate = (iso: string) => DATE.format(new Date(iso))
