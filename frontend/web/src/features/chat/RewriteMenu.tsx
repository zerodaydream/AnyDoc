import { WandSparkles } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { RewriteStyle } from '../../lib/api'
import { ActionButton } from './MessageActions'
import { REWRITES } from './rewrites'

/** Button under an answer that asks its question again as more detailed, shorter or simpler, in a new turn. */
export function RewriteMenu({ onPick }: { onPick: (style: RewriteStyle) => void }) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLSpanElement>(null)
  const items = useRef<(HTMLButtonElement | null)[]>([])

  useEffect(() => {
    if (!open) return
    items.current[0]?.focus({ preventScroll: true })
    const away = (e: MouseEvent) => !root.current?.contains(e.target as Node) && setOpen(false)
    window.addEventListener('mousedown', away)
    return () => window.removeEventListener('mousedown', away)
  }, [open])

  const move = (by: number) => {
    const i = items.current.findIndex((b) => b === document.activeElement)
    items.current[(i + by + REWRITES.length) % REWRITES.length]?.focus()
  }

  return (
    <span ref={root} className="relative">
      <ActionButton label="Rewrite answer" pressed={open} onClick={() => setOpen((o) => !o)}>
        <WandSparkles size={14} aria-hidden className={open ? 'text-fg' : ''} />
      </ActionButton>
      {open && (
        <div
          role="menu"
          aria-label="Rewrite answer"
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.preventDefault()
              setOpen(false)
              root.current?.querySelector('button')?.focus()
            } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault()
              move(e.key === 'ArrowDown' ? 1 : -1)
            }
          }}
          className="ad-pop-up absolute bottom-9 left-0 z-30 w-40 rounded-lg border border-line bg-bg p-1 shadow-[0_6px_24px_rgb(0_0_0/0.28)]"
        >
          {REWRITES.map(({ style, label, hint, Icon }, i) => (
            <button
              key={style}
              ref={(el) => {
                items.current[i] = el
              }}
              type="button"
              role="menuitem"
              title={hint}
              style={{ animationDelay: `${40 + i * 35}ms` }}
              onClick={() => {
                setOpen(false)
                onPick(style)
              }}
              className="ad-pop-item group/item flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-[0.8125rem] text-fg outline-none transition-colors hover:bg-surface focus-visible:bg-surface"
            >
              <Icon
                size={14}
                aria-hidden
                className="shrink-0 text-muted transition-[color,transform] duration-150 group-hover/item:translate-x-0.5 group-hover/item:text-accent group-focus-visible/item:text-accent"
              />
              {label}
            </button>
          ))}
        </div>
      )}
    </span>
  )
}
