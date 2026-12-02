import { useRef } from 'react'
import { SIDEBAR_DEFAULT, SIDEBAR_MAX, SIDEBAR_MIN } from './sidebarWidth'

/** The sidebar's edge: drag to resize, double-click to reset, or focus it and use the arrow keys. */
export function SidebarResizer({ width, onResize, onDragging }: { width: number; onResize: (w: number) => void; onDragging: (on: boolean) => void }) {
  const start = useRef<{ x: number; w: number } | null>(null)
  const end = () => {
    start.current = null
    onDragging(false)
    document.body.style.cursor = ''
    document.body.style.userSelect = ''
  }
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize sidebar"
      aria-valuemin={SIDEBAR_MIN}
      aria-valuemax={SIDEBAR_MAX}
      aria-valuenow={width}
      tabIndex={0}
      title="Drag to resize. Double-click to reset."
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId)
        start.current = { x: e.clientX, w: width }
        onDragging(true)
        document.body.style.cursor = 'col-resize'
        document.body.style.userSelect = 'none'
      }}
      onPointerMove={(e) => start.current && onResize(start.current.w + e.clientX - start.current.x)}
      onPointerUp={end}
      onPointerCancel={end}
      onDoubleClick={() => onResize(SIDEBAR_DEFAULT)}
      onKeyDown={(e) => {
        if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
          e.preventDefault()
          onResize(width + (e.key === 'ArrowRight' ? 16 : -16))
        }
      }}
      className="group relative z-20 -ml-px w-px shrink-0 cursor-col-resize touch-none bg-line outline-none"
    >
      {/* A wider grab area than the hairline; it lights up on hover, drag and focus. */}
      <span aria-hidden className="absolute inset-y-0 -left-1.5 -right-1.5" />
      <span
        aria-hidden
        className="absolute inset-y-0 -left-px w-[3px] bg-accent opacity-0 transition-opacity duration-150 group-hover:opacity-60 group-focus-visible:opacity-100 group-active:opacity-100"
      />
    </div>
  )
}
