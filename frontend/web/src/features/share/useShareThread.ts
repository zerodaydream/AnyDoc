import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, shareUrl, type ShareAccess } from '../../lib/api'
import { copyWhenReady } from '../../lib/clipboard'
import { useToast } from '../../stores/toast'
import { linkDays } from './canShare'
import { useSharedLinks } from './store'

/** Shares a whole conversation: makes (or refreshes) its public link, copies it and says so in a toast. */
export function useShareThread(sessionId: string) {
  const qc = useQueryClient()
  const [busy, setBusy] = useState<ShareAccess | null>(null) // the kind of link being made
  const share = async (access: ShareAccess = 'sources') => {
    if (busy) return
    setBusy(access)
    const made = api.createShare(sessionId, undefined, access)
    try {
      await copyWhenReady(made.then((l) => shareUrl(l.token)))
      useToast.getState().show({
        tone: 'success',
        title: access === 'document' ? 'Public link with document copied' : 'Public link copied',
        body:
          access === 'document'
            ? `Anyone with the link can view this conversation and download the file for ${linkDays('document')} days.`
            : `Anyone with the link can view this conversation for ${linkDays('sources')} days.`,
        action: { label: 'Manage links', run: useSharedLinks.getState().show },
      })
    } catch {
      const link = await made.catch(() => null)
      useToast.getState().show(
        link
          ? { tone: 'error', title: 'Link created, but not copied', body: 'Open it from Manage links and copy the address.', action: { label: 'Manage links', run: useSharedLinks.getState().show } }
          : { tone: 'error', title: 'Couldn’t create the link', body: 'Try again in a moment.' },
      )
    } finally {
      setBusy(null)
      void qc.invalidateQueries({ queryKey: ['shares'] })
    }
  }
  return { share, busy }
}
