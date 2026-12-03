import { FileText } from 'lucide-react'
import { Dialog } from '../../components/ui/Dialog'
import { Spinner } from '../../components/ui/Spinner'
import { linkDays } from './canShare'

/** The one question before a conversation is shared with its whole document (Pro). */
export function ShareDocumentConfirm({ title, busy, onCancel, onConfirm }: { title: string; busy: boolean; onCancel: () => void; onConfirm: () => void }) {
  return (
    <Dialog
      title="Share with the document?"
      onClose={onCancel}
      footer={
        <>
          <button type="button" onClick={onCancel} className="h-9 rounded-full px-4 text-[0.8438rem] font-medium text-fg hover:bg-surface">
            Cancel
          </button>
          <button
            type="button"
            data-autofocus
            onClick={onConfirm}
            disabled={busy}
            className="flex h-9 items-center gap-2 rounded-full bg-fg px-4 text-[0.8438rem] font-medium text-bg hover:opacity-90 disabled:cursor-wait"
          >
            <FileText size={15} aria-hidden />
            Create link with document
            {busy && <Spinner size={14} />}
          </button>
        </>
      }
    >
      <p className="text-fg/90">
        The link shows <span className="font-medium text-fg">{title}</span> together with the whole file it is about.
      </p>
      <p className="mt-3 rounded-lg border border-line bg-surface/60 px-3 py-2 text-[0.8125rem] leading-5 text-fg/90">
        <span className="font-medium text-fg">Note: </span>
        <span>Anyone with this link can view and download the whole file for {linkDays('document')} days. You can delete the link any time in Shared links.</span>
      </p>
    </Dialog>
  )
}
