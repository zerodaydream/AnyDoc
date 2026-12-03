import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

/** Small anchored menu: click to open, Esc or outside click to close, opens upward from the composer. Drawn in a
 * portal and kept inside the window, so a narrow chat pane can't clip it. */
export function Menu({
  label,
  trigger,
  children,
  disabled,
  title,
}: {
  label: string
  trigger: ReactNode
  children: (close: () => void) => ReactNode
  disabled?: boolean
  title?: string
}) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<{ left: number; bottom: number } | null>(null)
  useLayoutEffect(() => {
    if (!open || !root.current || !menu.current) return setPos(null)
    const r = root.current.getBoundingClientRect()
    const w = menu.current.offsetWidth
    // right-aligned to the button, as before, but never past either edge of the window
    setPos({ left: Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8)), bottom: window.innerHeight - r.top + 8 })
  }, [open])
  useEffect(() => {
    if (!open) return
    const close = (e: KeyboardEvent | MouseEvent) => {
      const inside = (n: Node) => root.current?.contains(n) || menu.current?.contains(n)
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !inside(e.target as Node)) setOpen(false)
    }
    window.addEventListener('keydown', close)
    window.addEventListener('mousedown', close)
    return () => {
      window.removeEventListener('keydown', close)
      window.removeEventListener('mousedown', close)
    }
  }, [open])
  return (
    <div ref={root} className="relative">
      <button
        type="button"
        disabled={disabled}
        title={title}
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className={`flex h-8 items-center gap-1.5 rounded-lg px-2 text-[0.8125rem] text-muted hover:bg-line/60 hover:text-fg disabled:opacity-50 disabled:hover:bg-transparent ${open ? 'bg-line/60 text-fg' : ''}`}
      >
        {trigger}
      </button>
      {open &&
        createPortal(
          <div
            ref={menu}
            role="menu"
            aria-label={label}
            style={pos ?? { visibility: 'hidden', left: 0, bottom: 0 }}
            className="fixed z-50 min-w-56 rounded-xl border border-line bg-bg p-1 shadow-[0_8px_30px_rgb(0_0_0/0.35)]"
          >
            {children(() => setOpen(false))}
          </div>,
          document.body,
        )}
    </div>
  )
}

export function MenuItem({
  selected,
  onSelect,
  children,
  disabled,
}: {
  selected: boolean
  onSelect: () => void
  children: ReactNode
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      role="menuitemradio"
      aria-checked={selected}
      disabled={disabled}
      onClick={onSelect}
      className={`flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left text-[0.8125rem] disabled:opacity-40 ${
        selected ? 'bg-surface text-fg' : 'text-fg/90 hover:bg-surface/70'
      }`}
    >
      {children}
    </button>
  )
}
