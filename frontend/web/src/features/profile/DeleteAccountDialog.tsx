import { useMutation } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { Dialog } from '../../components/ui/Dialog'
import { AuthError, authApi } from '../../lib/auth'

const WORD = 'delete'

/** Danger-zone confirmation: says what goes and when, and asks for the word "delete" before the button works. */
export function DeleteAccountDialog({
  days,
  onClose,
  onDeleted,
}: {
  days: number
  onClose: () => void
  onDeleted: (until: string) => void
}) {
  const [typed, setTyped] = useState('')
  const inputId = useId()
  const ready = typed.trim().toLowerCase() === WORD
  const remove = useMutation({ mutationFn: () => authApi.deleteAccount(WORD), onSuccess: onDeleted })
  const error = remove.error instanceof AuthError ? remove.error.message : remove.error ? 'Couldn’t delete the account. Try again.' : null

  return (
    <Dialog
      title="Delete your account?"
      onClose={onClose}
      footer={
        <>
          <button data-autofocus onClick={onClose} className="h-9 rounded-lg px-3.5 font-medium text-fg hover:bg-surface">
            Cancel
          </button>
          <button
            form="delete-account"
            type="submit"
            disabled={!ready || remove.isPending}
            className="h-9 rounded-lg bg-danger px-3.5 font-medium text-white hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {remove.isPending ? 'Deleting…' : 'Delete account'}
          </button>
        </>
      }
    >
      <p>
        Your account is locked straight away and deleted for good after {days} {days === 1 ? 'day' : 'days'}. That removes:
      </p>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-fg/90">
        <li>every document you uploaded, with its text and search index</li>
        <li>all conversations and share links</li>
        <li>your profile, plan and sign-in</li>
      </ul>
      <p className="mt-3">Changed your mind? Sign in before then and choose Restore account. After that it can’t be undone.</p>
      <form
        id="delete-account"
        className="mt-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (ready && !remove.isPending) remove.mutate()
        }}
      >
        <label htmlFor={inputId} className="text-[0.8125rem] text-muted">
          Type <b className="font-mono text-fg">{WORD}</b> to confirm
        </label>
        <input
          id={inputId}
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          className="mt-1.5 block h-10 w-full rounded-lg border border-line bg-bg px-3 font-mono text-[0.9375rem] text-fg outline-none focus:border-danger"
        />
        {error && (
          <p role="alert" className="mt-2 text-[0.8125rem] text-danger">
            {error}
          </p>
        )}
      </form>
    </Dialog>
  )
}
