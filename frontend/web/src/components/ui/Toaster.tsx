import { CircleAlert, CircleCheck, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { useToast } from '../../stores/toast'

const SHOW_MS = 6000

/** Renders the current toast at the top of the screen; it slides in, waits (longer while hovered), then leaves. */
export function Toaster() {
  const { toast, dismiss } = useToast()
  const [hover, setHover] = useState(false)
  const [leavingId, setLeavingId] = useState<number | null>(null) // the toast that is on its way out
  const leaving = toast != null && leavingId === toast.id

  useEffect(() => {
    if (!toast || hover) return
    const t = setTimeout(() => setLeavingId(toast.id), SHOW_MS)
    return () => clearTimeout(t)
  }, [toast, hover])
  useEffect(() => {
    if (!leaving) return
    const t = setTimeout(dismiss, 200)
    return () => clearTimeout(t)
  }, [leaving, dismiss])

  if (!toast) return null
  const ok = toast.tone === 'success'
  return createPortal(
    <div className="pointer-events-none fixed inset-x-0 top-4 z-[80] flex justify-center px-4">
      <div
        key={toast.id}
        role={ok ? 'status' : 'alert'}
        onMouseEnter={() => setHover(true)}
        onMouseLeave={() => setHover(false)}
        className={`${leaving ? 'ad-toast-out' : 'ad-toast-in'} pointer-events-auto flex w-full max-w-[640px] items-center gap-3 rounded-xl px-4 py-3 text-white shadow-[0_10px_30px_rgb(0_0_0/0.3)] ${
          ok ? 'bg-success' : 'bg-danger'
        }`}
      >
        {ok ? <CircleCheck size={18} className="shrink-0" aria-hidden /> : <CircleAlert size={18} className="shrink-0" aria-hidden />}
        <div className="min-w-0 flex-1">
          <p className="text-[0.875rem] font-semibold leading-5">{toast.title}</p>
          {toast.body && <p className="text-[0.8125rem] leading-5 text-white/85">{toast.body}</p>}
        </div>
        {toast.action && (
          <button
            type="button"
            onClick={() => {
              toast.action?.run()
              dismiss()
            }}
            className="h-8 shrink-0 rounded-full bg-white/15 px-3.5 text-[0.8125rem] font-medium transition-colors hover:bg-white/25"
          >
            {toast.action.label}
          </button>
        )}
        <button type="button" onClick={() => setLeavingId(toast.id)} aria-label="Dismiss" className="grid size-7 shrink-0 place-items-center rounded-md text-white/80 hover:bg-white/15 hover:text-white">
          <X size={15} aria-hidden />
        </button>
      </div>
    </div>,
    document.body,
  )
}
