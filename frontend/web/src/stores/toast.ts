import { create } from 'zustand'

export type Toast = {
  id: number
  tone: 'success' | 'error'
  title: string
  body?: string
  action?: { label: string; run: () => void }
}

let next = 0

/** Short notices in the corner. One at a time: a new one replaces the last. */
export const useToast = create<{ toast: Toast | null; show: (t: Omit<Toast, 'id'>) => void; dismiss: () => void }>((set) => ({
  toast: null,
  show: (t) => set({ toast: { ...t, id: ++next } }),
  dismiss: () => set({ toast: null }),
}))
