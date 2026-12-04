import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Dialog } from '../../components/ui/Dialog'
import { api } from '../../lib/api'
import { useUi } from '../../stores/ui'

/** Upload refusals that keep nothing (backend pipeline REFUSED): explicit pictures, malware, a file not scannable. */
export const REFUSED = new Set(['content_blocked', 'malware_found', 'scan_incomplete'])

/** Shown when the server refused an upload's content; closing it deletes the conversation and its document. */
export function BlockedFileDialog({ sessionId, message }: { sessionId: string; message: string }) {
  const qc = useQueryClient()
  const openSession = useUi((s) => s.openSession)
  const remove = useMutation({
    mutationFn: () => api.deleteSession(sessionId),
    onSettled: () => {
      openSession(null, { force: true })
      void qc.invalidateQueries({ queryKey: ['sessions'] })
      void qc.invalidateQueries({ queryKey: ['documents'] })
      void qc.invalidateQueries({ queryKey: ['me'] })
    },
  })
  const close = () => {
    if (!remove.isPending) remove.mutate()
  }
  return (
    <Dialog
      title="File not uploaded"
      onClose={close}
      footer={
        <button
          data-autofocus
          onClick={close}
          disabled={remove.isPending}
          className="h-9 rounded-lg bg-accent px-3.5 font-medium text-on-accent hover:opacity-90"
        >
          OK
        </button>
      }
    >
      <p>{message}</p>
    </Dialog>
  )
}
