import { Dialog } from '../../components/ui/Dialog'
import { useAnswering } from '../../stores/answering'

/** Asks before leaving a conversation whose answer is still being written. */
export function StopAnswerDialog() {
  const { pending, confirm, cancel } = useAnswering()
  if (!pending) return null
  return (
    <Dialog
      title="Stop this answer?"
      onClose={cancel}
      footer={
        <>
          <button data-autofocus onClick={cancel} className="h-9 rounded-lg px-3.5 font-medium text-fg hover:bg-surface">
            Keep waiting
          </button>
          <button onClick={confirm} className="h-9 rounded-lg bg-accent px-3.5 font-medium text-on-accent hover:opacity-90">
            Stop and leave
          </button>
        </>
      }
    >
      <p>EveryDoc is still writing this answer. If you leave now, it stops, and only the part already checked against your file is kept.</p>
    </Dialog>
  )
}
