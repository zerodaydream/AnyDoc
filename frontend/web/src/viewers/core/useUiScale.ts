import { useEffect, useState } from 'react'

/** The fluid UI scale (root font size / 16), so text-like viewers draw 100% zoom at the same size as the app around them. */
export function useUiScale(): number {
  const [ui, setUi] = useState(read)
  useEffect(() => {
    const on = () => setUi(read())
    window.addEventListener('resize', on)
    return () => window.removeEventListener('resize', on)
  }, [])
  return ui
}

function read(): number {
  const px = parseFloat(getComputedStyle(document.documentElement).fontSize)
  return Number.isFinite(px) && px > 0 ? px / 16 : 1
}
