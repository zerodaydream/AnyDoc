import { ChevronRight } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Spinner } from './Spinner'

export type PopItem = {
  label: string
  icon: ReactNode
  onSelect?: () => void
  danger?: boolean
  busy?: boolean
  keepOpen?: boolean
  children?: PopItem[] // choices that open under this item, inside the same menu
}

const anyBusy = (items: PopItem[]): boolean => items.some((i) => i.busy || (i.children && anyBusy(i.children)))

/** A small menu anchored to its button, drawn in a portal so scrolling lists can't clip it. Opens below, or above
 * when there's no room; Esc, an outside click or a scroll closes it. A `busy` item shows a spinner for its icon; an
 * item with `children` opens them beneath it. */
export function PopMenu({ label, trigger, items, className = '' }: { label: string; trigger: ReactNode; items: PopItem[]; className?: string }) {
  const [open, setOpen] = useState(false)
  const [pos, setPos] = useState<{ left: number; top: number; up: boolean } | null>(null)
  const button = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const busy = anyBusy(items)
  const [expanded, setExpanded] = useState<string | null>(null)
  const wasBusy = useRef(false)
  useEffect(() => {
    if (wasBusy.current && !busy) setOpen(false) // the work an item started is done: the menu has served
    wasBusy.current = busy
  }, [busy])

  useLayoutEffect(() => {
    if (!open || !button.current) return
    const r = button.current.getBoundingClientRect()
    const up = r.bottom + 160 > window.innerHeight
    setPos({ left: Math.min(r.left, window.innerWidth - 200), top: up ? r.top - 6 : r.bottom + 6, up })
  }, [open])

  useEffect(() => {
    if (!open) return
    menu.current?.querySelector<HTMLElement>('[role=menuitem]')?.focus({ preventScroll: true })
    const away = (e: MouseEvent) => {
      if (!menu.current?.contains(e.target as Node) && !button.current?.contains(e.target as Node)) setOpen(false)
    }
    const scroll = (e: Event) => !menu.current?.contains(e.target as Node) && setOpen(false)
    window.addEventListener('mousedown', away)
    window.addEventListener('scroll', scroll, true)
    return () => {
      window.removeEventListener('mousedown', away)
      window.removeEventListener('scroll', scroll, true)
    }
  }, [open])

  const move = (by: number) => {
    const all = [...(menu.current?.querySelectorAll<HTMLElement>('[role=menuitem]') ?? [])]
    const i = all.findIndex((b) => b === document.activeElement)
    all[(i + by + all.length) % all.length]?.focus()
  }

  return (
    <>
      <button
        ref={button}
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => {
          setExpanded(null) // every opening starts folded
          setOpen((o) => !o)
        }}
        className={`${className} ${open || busy ? 'opacity-100' : ''}`}
      >
        {trigger}
      </button>
      {open &&
        pos &&
        createPortal(
          <div
            ref={menu}
            role="menu"
            aria-label={label}
            style={{ left: pos.left, top: pos.top }}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.preventDefault()
                setOpen(false)
                button.current?.focus()
              } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault()
                move(e.key === 'ArrowDown' ? 1 : -1)
              }
            }}
            className={`${pos.up ? 'ad-pop-up -translate-y-full' : 'ad-pop-down'} fixed z-[70] w-48 rounded-lg border border-line bg-bg p-1 shadow-[0_8px_28px_rgb(0_0_0/0.3)]`}
          >
            {items.map((it, i) => {
              const open = expanded === it.label
              const row = (item: PopItem, k: number, child = false) => (
                <button
                  key={item.label}
                  type="button"
                  role="menuitem"
                  disabled={busy && !item.busy && !(item.children && anyBusy(item.children))}
                  aria-busy={item.busy || undefined}
                  aria-expanded={item.children ? expanded === item.label : undefined}
                  style={{ animationDelay: `${child ? 20 + k * 40 : 30 + k * 30}ms` }}
                  onClick={() => {
                    if (item.busy) return
                    if (item.children) return setExpanded((e) => (e === item.label ? null : item.label))
                    item.onSelect?.()
                    if (!item.keepOpen) setOpen(false)
                  }}
                  className={`ad-pop-item flex h-8 w-full items-center gap-2.5 rounded-md text-left text-[0.8125rem] outline-none transition-colors hover:bg-surface focus-visible:bg-surface disabled:opacity-50 ${
                    child ? 'pl-8 pr-2' : 'px-2'
                  } ${item.danger ? 'text-danger' : 'text-fg'} ${item.children && expanded === item.label ? 'bg-surface/60' : ''}`}
                >
                  <span className={`grid size-4 shrink-0 place-items-center ${item.danger ? '' : 'text-muted'}`}>
                    {item.busy ? <Spinner size={14} className="text-accent" /> : item.icon}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{item.label}</span>
                  {item.children && (
                    <ChevronRight size={14} aria-hidden className={`shrink-0 text-muted transition-transform duration-200 ${expanded === item.label ? 'rotate-90' : ''}`} />
                  )}
                </button>
              )
              return (
                <div key={it.label}>
                  {row(it, i)}
                  {open && it.children?.map((c, k) => row(c, k, true))}
                </div>
              )
            })}
          </div>,
          document.body,
        )}
    </>
  )
}
