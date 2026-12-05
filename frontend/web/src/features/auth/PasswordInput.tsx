import { useEffect, useRef, useState, type InputHTMLAttributes } from 'react'

const REACH = 2.2 // how far (svg units) the pupil may move from the centre

/** Password field with an eye button: closed (hidden) by default; open shows the password and its pupil follows
 * the pointer. Reduced motion keeps the pupil still. */
export function PasswordInput({ className = '', ...props }: Omit<InputHTMLAttributes<HTMLInputElement>, 'type'>) {
  const [shown, setShown] = useState(false)
  return (
    <div className="relative">
      <input
        {...props}
        type={shown ? 'text' : 'password'}
        // Hidden: Verdana draws round, evenly sized bullets; the UI font's are small and square. Placeholder unaffected.
        className={`${className} pr-11 ${shown ? '' : 'font-[Verdana,system-ui,sans-serif] tracking-[0.22em] [&:placeholder-shown]:font-[inherit] [&:placeholder-shown]:tracking-normal'}`}
      />
      <button
        type="button"
        onClick={() => setShown((s) => !s)}
        aria-label={shown ? 'Hide password' : 'Show password'}
        aria-pressed={shown}
        title={shown ? 'Hide password' : 'Show password'}
        className="absolute inset-y-0 right-1.5 my-auto grid size-7 place-items-center rounded-full text-muted transition-colors hover:bg-line/60 hover:text-fg focus-visible:bg-line/60 focus-visible:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
      >
        {shown ? <OpenEye /> : <ClosedEye />}
      </button>
    </div>
  )
}

function ClosedEye() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden data-eye="closed">
      <path d="M3 10c2.4 3.2 5.4 4.8 9 4.8s6.6-1.6 9-4.8" />
      <path d="M6.2 13.4 4.9 15.3M10 14.6l-.4 2.2M14 14.6l.4 2.2M17.8 13.4l1.3 1.9" />
    </svg>
  )
}

function OpenEye() {
  const ref = useRef<SVGSVGElement>(null)
  const [pupil, setPupil] = useState({ x: 0, y: 0 })

  useEffect(() => {
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return
    let frame = 0
    const onMove = (e: PointerEvent) => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        const box = ref.current?.getBoundingClientRect()
        if (!box) return
        const dx = e.clientX - (box.left + box.width / 2)
        const dy = e.clientY - (box.top + box.height / 2)
        const dist = Math.hypot(dx, dy) || 1
        const pull = Math.min(1, dist / 80) * REACH // near the eye it looks less far off-centre
        setPupil({ x: (dx / dist) * pull, y: (dy / dist) * pull * 0.7 })
      })
    }
    window.addEventListener('pointermove', onMove)
    return () => {
      window.removeEventListener('pointermove', onMove)
      cancelAnimationFrame(frame)
    }
  }, [])

  return (
    <svg ref={ref} width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden data-eye="open">
      <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" strokeLinejoin="round" />
      <path d="M7 4.6 6.2 3.2M12 3.8V2.3M17 4.6l.8-1.4" />
      <circle cx={12 + pupil.x} cy={12 + pupil.y} r="3.1" fill="currentColor" stroke="none" style={{ transition: 'cx 80ms linear, cy 80ms linear' }} />
    </svg>
  )
}
