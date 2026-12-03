import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Dialog } from '../../components/ui/Dialog'
import { Spinner } from '../../components/ui/Spinner'
import { Tooltip } from '../../components/ui/Tooltip'
import { api, shareUrl, type ShareOut } from '../../lib/api'
import { longDate, useSharedLinks } from './store'

const DAY = 86_400_000
const left = (iso: string) => {
  const days = Math.ceil((Date.parse(iso) - Date.now()) / DAY)
  return days <= 1 ? 'Tomorrow' : `In ${days} days`
}

/** The owner's public links: open, see when each expires, delete one or all. Deleting never touches the chat. */
export function ManageLinksDialog() {
  const { open, hide } = useSharedLinks()
  if (!open) return null
  return <Links onClose={hide} />
}

function Links({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient()
  const links = useQuery({ queryKey: ['shares'], queryFn: api.shares })
  const [confirming, setConfirming] = useState(false)
  const drop = (gone: (l: ShareOut) => boolean) => qc.setQueryData<ShareOut[]>(['shares'], (old) => old?.filter((l) => !gone(l)))
  const one = useMutation({ mutationFn: (id: string) => api.deleteShare(id), onSuccess: (_, id) => drop((l) => l.id === id) })
  const all = useMutation({
    mutationFn: api.deleteAllShares,
    onSuccess: () => {
      drop(() => true)
      setConfirming(false)
    },
  })
  const rows = links.data ?? []

  return (
    <Dialog
      title="Shared links"
      onClose={onClose}
      wide
      footer={
        rows.length > 0 &&
        (confirming ? (
          <div className="ad-pop-item flex items-center gap-2">
            <span className="mr-1 text-[0.8125rem] text-muted">Every link stops working.</span>
            <button type="button" onClick={() => setConfirming(false)} className="h-8 rounded-full px-3.5 text-[0.8125rem] font-medium text-fg hover:bg-surface">
              Cancel
            </button>
            <button
              type="button"
              onClick={() => all.mutate()}
              disabled={all.isPending}
              className="flex h-8 items-center gap-2 rounded-full bg-danger px-3.5 text-[0.8125rem] font-medium text-white hover:opacity-90"
            >
              Delete all
              {all.isPending && <Spinner size={13} />}
            </button>
          </div>
        ) : (
          <button type="button" onClick={() => setConfirming(true)} className="h-8 rounded-full bg-danger/15 px-3.5 text-[0.8125rem] font-medium text-danger hover:bg-danger/25">
            Delete all shared links
          </button>
        ))
      }
    >
      <p className="text-[0.8438rem] leading-5 text-muted">
        Anyone with a shared link can view that message or conversation until it expires. Sources links show only the cited passages; Document
        links also let people view and download the file. Deleting a link stops others viewing it; it does not delete your conversation.
      </p>
      {links.isPending ? (
        <div className="grid h-32 place-items-center text-muted">
          <Spinner size={18} />
        </div>
      ) : links.isError ? (
        <p role="alert" className="mt-4 text-[0.8125rem] text-danger">
          Couldn’t load your shared links.
        </p>
      ) : rows.length === 0 ? (
        <p className="mt-4 rounded-xl border border-dashed border-line px-4 py-8 text-center text-[0.8438rem] text-muted">You have no shared links.</p>
      ) : (
        <div className="mt-4 overflow-hidden rounded-xl border border-line">
          <table className="w-full table-fixed text-left text-[0.8438rem]">
            <thead className="bg-sunken text-[0.7812rem] text-muted">
              <tr>
                <th className="px-3.5 py-2.5 font-medium">Name</th>
                <th className="hidden w-28 px-3 py-2.5 font-medium sm:table-cell">Type</th>
                <th className="w-28 px-3 py-2.5 font-medium">Access</th>
                <th className="w-32 px-3 py-2.5 font-medium sm:w-40">Date shared</th>
                <th className="hidden w-28 px-3 py-2.5 font-medium sm:table-cell">Expires</th>
                <th className="w-12 px-2 py-2.5">
                  <span className="sr-only">Delete</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((l, i) => (
                <tr key={l.id} className="ad-pop-item border-t border-line" style={{ animationDelay: `${Math.min(i, 8) * 25}ms` }}>
                  <td className="truncate px-3.5 py-2.5">
                    <a href={shareUrl(l)} target="_blank" rel="noreferrer" className="text-fg underline decoration-line underline-offset-2 hover:decoration-fg">
                      {l.title}
                    </a>
                  </td>
                  <td className="hidden px-3 py-2.5 text-muted sm:table-cell">{l.kind === 'thread' ? 'Conversation' : 'Message'}</td>
                  <td className="px-3 py-2.5">
                    {l.access === 'document' ? (
                      <span className="inline-flex items-center gap-1 rounded-full bg-warn/12 px-2 py-0.5 text-[0.75rem] font-medium text-warn">Document</span>
                    ) : (
                      <span className="text-[0.8125rem] text-muted">Sources</span>
                    )}
                  </td>
                  <td className="px-3 py-2.5 text-muted">{longDate(l.created_at)}</td>
                  <td className="hidden px-3 py-2.5 text-muted sm:table-cell">{left(l.expires_at)}</td>
                  <td className="px-2 py-1.5 text-right">
                    <Tooltip content="Delete link">
                      <button
                        type="button"
                        onClick={() => one.mutate(l.id)}
                        disabled={one.isPending && one.variables === l.id}
                        aria-label={`Delete link ${l.title}`}
                        className="grid size-8 place-items-center rounded-md text-muted transition-colors hover:bg-danger/15 hover:text-danger"
                      >
                        {one.isPending && one.variables === l.id ? <Spinner size={14} /> : <Trash2 size={14} aria-hidden />}
                      </button>
                    </Tooltip>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {(one.isError || all.isError) && (
        <p role="alert" className="mt-3 text-[0.8125rem] text-danger">
          Couldn’t delete. Try again.
        </p>
      )}
    </Dialog>
  )
}
