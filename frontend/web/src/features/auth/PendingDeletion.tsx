import { useMutation } from '@tanstack/react-query'
import { Wordmark } from '../../components/Logo'
import { AuthError } from '../../lib/auth'

/** Signing in to an account pending deletion: say when it goes, and offer to restore it or sign out. */
export function PendingDeletion({ until, onRestore, onSignOut }: { until: string; onRestore: () => Promise<void>; onSignOut: () => void }) {
  const restore = useMutation({ mutationFn: onRestore })
  const date = new Date(until).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' })
  return (
    <div className="grid h-full overflow-y-auto bg-bg px-4 py-10">
      <main className="m-auto w-full max-w-[380px] text-center">
        <div className="mb-8 flex justify-center">
          <Wordmark height={40} />
        </div>
        <h1 className="font-serif text-[1.5rem] leading-tight text-fg">Your account is scheduled for deletion</h1>
        <p className="mt-3 text-[0.875rem] leading-6 text-muted">
          It will be deleted for good on <b className="font-medium text-fg">{date}</b>, with all its documents and conversations.
          Restore it to keep everything as it was.
        </p>
        {restore.error && (
          <p role="alert" className="mt-4 text-[0.8125rem] text-danger">
            {restore.error instanceof AuthError ? restore.error.message : 'Couldn’t restore the account. Try again.'}
          </p>
        )}
        <button
          onClick={() => restore.mutate()}
          disabled={restore.isPending}
          className="mt-6 h-10 w-full rounded-md bg-accent text-[0.875rem] font-medium text-on-accent hover:bg-accent-strong disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
          {restore.isPending ? 'Restoring…' : 'Restore account'}
        </button>
        <button onClick={onSignOut} className="mt-3 text-[0.8125rem] text-muted underline-offset-2 hover:text-fg hover:underline">
          Sign out
        </button>
      </main>
    </div>
  )
}
