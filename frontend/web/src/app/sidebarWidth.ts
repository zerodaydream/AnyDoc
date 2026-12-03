import { useState } from 'react'

export const SIDEBAR_DEFAULT = 264
export const SIDEBAR_MIN = 220
export const SIDEBAR_MAX = 440
const KEY = 'everydoc.sidebarWidth'
const clamp = (w: number) => Math.round(Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, w)))

/** The conversations sidebar's width, remembered in this browser. */
export function useSidebarWidth() {
  const [width, setWidth] = useState(() => {
    try {
      const saved = Number(localStorage.getItem(KEY))
      return saved ? clamp(saved) : SIDEBAR_DEFAULT
    } catch {
      return SIDEBAR_DEFAULT
    }
  })
  const set = (w: number) => {
    const next = clamp(w)
    setWidth(next)
    try {
      localStorage.setItem(KEY, String(next))
    } catch {
      /* private mode: the width holds for this visit */
    }
  }
  return [width, set] as const
}
