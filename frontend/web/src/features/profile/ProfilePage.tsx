import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Camera, LifeBuoy, LogOut, MessageSquareText } from 'lucide-react'
import { useRef, useState } from 'react'
import { Avatar } from '../../components/Avatar'
import { shrinkPicture } from '../../lib/picture'
import { api, ApiError } from '../../lib/api'
import { authApi, type Me } from '../../lib/auth'
import { useAccount } from '../../stores/account'
import { useToast } from '../../stores/toast'
import { useUi } from '../../stores/ui'
import { planLabel, usePlan, usePlansDialog } from '../plans/plan'
import { UsageMeter } from '../plans/UsageMeter'
import { DeleteAccountDialog } from './DeleteAccountDialog'

type Kind = 'feedback' | 'support'
const KINDS: { kind: Kind; label: string; icon: typeof LifeBuoy; placeholder: string }[] = [
  { kind: 'feedback', label: 'Feedback', icon: MessageSquareText, placeholder: 'What works, what doesn’t, what you’d like next…' },
  { kind: 'support', label: 'Support', icon: LifeBuoy, placeholder: 'What went wrong? Name the file type and what you tried.' },
]
const MAX = 4000

/** Profile: who is signed in, their plan, a form to send feedback or ask for support, and deleting the account. */
export function ProfilePage() {
  const openProfile = useUi((s) => s.openProfile)
  const { me, signOut, set: setAccount } = useAccount()
  const plan = usePlan()
  const showPlans = usePlansDialog((s) => s.show)
  const toast = useToast((s) => s.show)
  const [kind, setKind] = useState<Kind>('feedback')
  const [text, setText] = useState('')
  const send = useMutation({
    mutationFn: () => api.sendFeedback(kind, text.trim()),
    onSuccess: () => {
      setText('')
      toast({ tone: 'success', title: kind === 'support' ? 'Support request sent' : 'Thanks for the feedback', body: 'We read every message.' })
    },
    onError: () => toast({ tone: 'error', title: 'Couldn’t send that', body: 'Try again in a moment.' }),
  })
  const name = me?.username ?? me?.email ?? 'Account'
  const qc = useQueryClient()
  const picker = useRef<HTMLInputElement>(null)
  const meQ = useQuery({ queryKey: ['me'], queryFn: authApi.me, enabled: !!me, initialData: me ?? undefined, staleTime: 30_000 })
  const hasPicture = !!meQ.data?.avatar
  const authConfig = useQuery({ queryKey: ['auth-config'], queryFn: authApi.config, staleTime: Infinity }).data
  const supportEmail = authConfig?.support_email
  const graceDays = authConfig?.deletion_grace_days ?? 7
  const [deleting, setDeleting] = useState(false)
  const setVersion = (avatar: string | null) => qc.setQueryData<Me>(['me'], (m) => (m ? { ...m, avatar } : m))
  const picture = useMutation({
    mutationFn: async (file: File | null) => {
      if (!file) return void (await api.removeAvatar())
      return (await api.setAvatar(await shrinkPicture(file))).version
    },
    onSuccess: (version) => setVersion(version ?? null),
    onError: (e) =>
      toast({ tone: 'error', title: 'Couldn’t update the picture', body: e instanceof ApiError ? e.message : 'Use a PNG, JPEG or WebP image.' }),
  })
  const current = KINDS.find((k) => k.kind === kind) ?? KINDS[0]

  return (
    <div className="ad-enter h-full overflow-y-auto">
      <div className="mx-auto max-w-[640px] px-6 pb-24 pt-6 lg:pt-14">
        <button
          onClick={() => openProfile(false)}
          className="-ml-2 flex h-8 items-center gap-1.5 rounded-md px-2 text-[0.8125rem] text-muted hover:bg-surface hover:text-fg"
        >
          <ArrowLeft size={15} aria-hidden />
          Back
        </button>
        <h1 className="mt-6 font-serif text-[1.75rem] leading-[2.25rem] tracking-[-0.01em] text-fg">Profile</h1>

        <section aria-label="Account" className="mt-6 flex items-center gap-4 rounded-xl border border-line bg-surface/40 p-4">
          <div className="flex shrink-0 flex-col items-center gap-1">
            <button
              type="button"
              onClick={() => picker.current?.click()}
              disabled={!me || picture.isPending}
              aria-label={hasPicture ? 'Change profile picture' : 'Add a profile picture'}
              className="group relative rounded-full disabled:cursor-default"
            >
              <Avatar size={56} className={picture.isPending ? 'opacity-50' : ''} />
              {me && (
                <span className="absolute -bottom-0.5 -right-0.5 grid size-6 place-items-center rounded-full border-2 border-bg bg-accent text-bg group-hover:opacity-90">
                  <Camera size={12} aria-hidden />
                </span>
              )}
            </button>
            {hasPicture && (
              <button type="button" onClick={() => picture.mutate(null)} disabled={picture.isPending} className="text-[0.6875rem] text-muted hover:text-fg">
                Remove
              </button>
            )}
            <input
              ref={picker}
              type="file"
              accept="image/*"
              hidden
              onChange={(e) => {
                const f = e.target.files?.[0]
                e.target.value = ''
                if (f) picture.mutate(f)
              }}
            />
          </div>
          <div className="min-w-0 flex-1">
            <div className="truncate text-fg">{name}</div>
            {me?.username && me.email && <div className="truncate text-[0.8125rem] text-muted">{me.email}</div>}
            {plan && (
              <div className="mt-1 max-w-64">
                <UsageMeter plan={plan} />
              </div>
            )}
            {!me && <div className="text-[0.8125rem] text-muted">Local mode: no account.</div>}
          </div>
          {plan && (
            <button onClick={showPlans} className="shrink-0 rounded-lg border border-line px-3 py-1.5 text-[0.8125rem] text-fg hover:bg-surface">
              {planLabel(plan).startsWith('Free') ? 'Upgrade' : 'Plans'}
            </button>
          )}
        </section>

        <section aria-labelledby="contact-title" className="mt-10">
          <h2 id="contact-title" className="text-[1.0625rem] font-medium text-fg">
            Contact us
          </h2>
          <p className="mt-1 text-[0.875rem] text-muted">Tell us what to improve, or ask for help. Don’t include passwords or private document text.</p>
          <div role="radiogroup" aria-label="Message type" className="mt-4 inline-flex rounded-lg border border-line p-0.5">
            {KINDS.map(({ kind: k, label, icon: Icon }) => (
              <button
                key={k}
                role="radio"
                aria-checked={kind === k}
                onClick={() => setKind(k)}
                className={`flex h-8 items-center gap-1.5 rounded-md px-3 text-[0.8125rem] ${kind === k ? 'bg-surface text-fg' : 'text-muted hover:text-fg'}`}
              >
                <Icon size={14} aria-hidden />
                {label}
              </button>
            ))}
          </div>
          <form
            className="mt-3"
            onSubmit={(e) => {
              e.preventDefault()
              if (text.trim() && !send.isPending) send.mutate()
            }}
          >
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              maxLength={MAX}
              rows={6}
              placeholder={current.placeholder}
              aria-label={current.label}
              className="block w-full resize-y rounded-xl border border-line bg-bg px-3 py-2.5 text-[0.9375rem] leading-6 text-fg outline-none placeholder:text-muted focus:border-accent"
            />
            <div className="mt-2 flex items-center justify-between gap-3">
              <span className="text-[0.75rem] tabular-nums text-muted">
                {text.length.toLocaleString()} / {MAX.toLocaleString()}
              </span>
              <button
                type="submit"
                disabled={!text.trim() || send.isPending}
                className="h-9 rounded-lg bg-accent px-4 text-[0.875rem] font-medium text-bg hover:opacity-90 disabled:opacity-50"
              >
                {send.isPending ? 'Sending…' : 'Send'}
              </button>
            </div>
          </form>
          {supportEmail && (
            <p className="mt-4 text-[0.875rem] text-muted">
              You can also write to us at{' '}
              <a href={`mailto:${supportEmail}`} className="text-accent underline-offset-2 hover:underline">
                {supportEmail}
              </a>
              .
            </p>
          )}
        </section>

        {me && signOut && (
          <section aria-labelledby="danger-title" className="mt-10">
            <h2 id="danger-title" className="text-[1.0625rem] font-medium text-fg">
              Danger zone
            </h2>
            <div className="mt-3 flex flex-col gap-3 rounded-xl border border-danger/40 p-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0">
                <div className="text-[0.9375rem] text-fg">Delete account</div>
                <p className="mt-0.5 text-[0.8125rem] text-muted">
                  Removes your documents, conversations, share links and sign-in. You can restore it for {graceDays} days.
                </p>
              </div>
              <button
                onClick={() => setDeleting(true)}
                className="h-9 shrink-0 rounded-lg border border-danger/60 px-3.5 text-[0.875rem] font-medium text-danger hover:bg-danger hover:text-white"
              >
                Delete account
              </button>
            </div>
          </section>
        )}
        {deleting && (
          <DeleteAccountDialog
            days={graceDays}
            onClose={() => setDeleting(false)}
            onDeleted={(until) => {
              setDeleting(false)
              if (me) setAccount({ ...me, deletion_scheduled_for: until }, signOut) // AuthGate shows the restore screen
            }}
          />
        )}

        {signOut && (
          <section className="mt-10 border-t border-line pt-6">
            <button
              onClick={() => void signOut()}
              className="flex h-9 items-center gap-2 rounded-lg px-3 text-[0.875rem] text-muted hover:bg-surface hover:text-fg"
            >
              <LogOut size={15} aria-hidden />
              Sign out
            </button>
          </section>
        )}
      </div>
    </div>
  )
}
