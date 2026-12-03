import type { SupabaseClient } from '@supabase/supabase-js'
import { Moon, Sun } from 'lucide-react'
import { useEffect, useId, useState, type FormEvent, type ReactNode } from 'react'
import { Wordmark } from '../../components/Logo'
import { AuthError, authApi, friendly, type AuthConfig } from '../../lib/auth'
import { useUi } from '../../stores/ui'
import { PasswordInput } from './PasswordInput'

export type Screen = 'sign_in' | 'sign_up' | 'forgot' | 'recovery' | 'finish' | 'not_invited' | 'check_email' | 'reset_sent'

type Props = {
  screen: Screen
  cfg: AuthConfig
  client: SupabaseClient
  email?: string
  message?: string
  onScreen: (s: Screen, email?: string) => void
}

const input =
  'h-10 w-full rounded-md border border-line bg-surface px-3 text-[0.875rem] text-fg placeholder:text-muted focus:outline-2 focus:outline-offset-1 focus:outline-accent'
const primary =
  'h-10 w-full rounded-md bg-accent text-[0.875rem] font-medium text-on-accent hover:bg-accent-strong disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent'
const link = 'text-[0.8125rem] text-muted underline-offset-2 hover:text-fg hover:underline'
const MIN_PASSWORD = 8

/** Sign-in, sign-up, password reset and the invite-only notice: everything before the app opens. */
export function AuthScreen({ screen, cfg, client, email, message, onScreen }: Props) {
  return (
    <div className="relative grid h-full overflow-y-auto bg-bg px-4 py-10">
      <ThemeToggle />
      <main className="m-auto w-full max-w-[360px]">
        <div className="mb-8 flex justify-center">
          <Wordmark height={40} />
        </div>
        {screen === 'sign_in' && <SignInForm client={client} onScreen={onScreen} message={message} />}
        {screen === 'sign_up' && <SignUpForm cfg={cfg} client={client} onScreen={onScreen} />}
        {screen === 'forgot' && <ForgotForm onScreen={onScreen} />}
        {screen === 'recovery' && <NewPasswordForm client={client} />}
        {screen === 'finish' && <FinishForm client={client} email={email} />}
        {screen === 'check_email' && (
          <Notice title="Check your email">
            We sent a confirmation link to <b className="text-fg">{email}</b>. Open it to finish creating your account.
            <BackToSignIn onScreen={onScreen} />
          </Notice>
        )}
        {screen === 'reset_sent' && (
          <Notice title="Check your email">
            If an account matches, a link to choose a new password is on its way. It can take a minute.
            <BackToSignIn onScreen={onScreen} />
          </Notice>
        )}
        {screen === 'not_invited' && (
          <Notice title="You’re not on the list yet">
            EveryDoc is invite-only for now{email ? <> and <b className="text-fg">{email}</b> hasn’t been invited</> : null}. Ask
            for an invite, then sign in again.
            <button className={`${primary} mt-6`} onClick={() => void client.auth.signOut()}>
              Use another account
            </button>
          </Notice>
        )}
      </main>
    </div>
  )
}

function ThemeToggle() {
  const { theme, toggleTheme } = useUi()
  const label = theme === 'dark' ? 'Light theme' : 'Dark theme'
  return (
    <button
      onClick={toggleTheme}
      aria-label={label}
      title={label}
      className="absolute right-3 top-3 grid size-8 place-items-center rounded-md text-muted hover:bg-surface hover:text-fg"
    >
      {theme === 'dark' ? <Sun size={16} aria-hidden /> : <Moon size={16} aria-hidden />}
    </button>
  )
}

function Heading({ children, sub }: { children: ReactNode; sub?: ReactNode }) {
  return (
    <header className="mb-6 text-center">
      <h1 className="font-serif text-[1.5rem] leading-tight text-fg">{children}</h1>
      {sub && <p className="mt-2 text-[0.875rem] text-muted">{sub}</p>}
    </header>
  )
}

function Notice({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="text-center">
      <Heading>{title}</Heading>
      <div className="text-[0.875rem] leading-6 text-muted">{children}</div>
    </section>
  )
}

function BackToSignIn({ onScreen }: { onScreen: Props['onScreen'] }) {
  return (
    <div className="mt-6">
      <button className={link} onClick={() => onScreen('sign_in')}>
        Back to sign in
      </button>
    </div>
  )
}

function Field({ label, children, hint }: { label: string; children: (id: string) => ReactNode; hint?: ReactNode }) {
  const id = useId()
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-[0.8125rem] text-fg">
        {label}
      </label>
      {children(id)}
      {hint}
    </div>
  )
}

function Problem({ message }: { message: string | null }) {
  if (!message) return null
  return (
    <p role="alert" className="text-[0.8125rem] text-danger">
      {message}
    </p>
  )
}

function GoogleButton({ client }: { client: SupabaseClient }) {
  const [busy, setBusy] = useState(false)
  return (
    <button
      type="button"
      disabled={busy}
      onClick={async () => {
        setBusy(true)
        const { error } = await client.auth.signInWithOAuth({ provider: 'google', options: { redirectTo: window.location.origin } })
        if (error) setBusy(false)
      }}
      className="flex h-10 w-full items-center justify-center gap-2.5 rounded-md border border-line bg-surface text-[0.875rem] text-fg hover:border-muted disabled:opacity-60"
    >
      <svg width="16" height="16" viewBox="0 0 48 48" aria-hidden>
        <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
        <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
        <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
        <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
      </svg>
      Continue with Google
    </button>
  )
}

function Or() {
  return (
    <div className="my-5 flex items-center gap-3 text-[0.75rem] text-muted" aria-hidden>
      <span className="h-px flex-1 bg-line" />
      or
      <span className="h-px flex-1 bg-line" />
    </div>
  )
}

function SignInForm({ client, onScreen, message }: { client: SupabaseClient; onScreen: Props['onScreen']; message?: string }) {
  const [identifier, setIdentifier] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(message ?? null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const ident = identifier.trim()
      if (ident.includes('@')) {
        const { error } = await client.auth.signInWithPassword({ email: ident, password })
        if (error) throw new AuthError('bad_credentials', friendly(error.message))
      } else {
        const tokens = await authApi.usernameSignIn(ident, password)
        const { error } = await client.auth.setSession(tokens)
        if (error) throw new AuthError('bad_credentials', friendly(error.message))
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed. Try again.')
      setBusy(false)
    }
  }

  return (
    <section>
      <Heading sub="Ask your documents. Every answer shows where it came from.">Sign in to EveryDoc</Heading>
      <GoogleButton client={client} />
      <Or />
      <form className="space-y-4" onSubmit={submit} noValidate>
        <Field label="Email or username">
          {(id) => <input id={id} className={input} autoComplete="username" value={identifier} onChange={(e) => setIdentifier(e.target.value)} required />}
        </Field>
        <Field
          label="Password"
          hint={
            <div className="text-right">
              <button type="button" className={link} onClick={() => onScreen('forgot')}>
                Forgot password?
              </button>
            </div>
          }
        >
          {(id) => <PasswordInput id={id} className={input} autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />}
        </Field>
        <Problem message={error} />
        <button className={primary} disabled={busy || !identifier.trim() || !password}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
      <p className="mt-6 text-center text-[0.8125rem] text-muted">
        New here?{' '}
        <button className="text-accent underline-offset-2 hover:underline" onClick={() => onScreen('sign_up')}>
          Create an account
        </button>
      </p>
    </section>
  )
}

function SignUpForm({ cfg, client, onScreen }: { cfg: AuthConfig; client: SupabaseClient; onScreen: Props['onScreen'] }) {
  const [email, setEmail] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [checked, setChecked] = useState<{ name: string; ok: boolean; text: string } | null>(null)
  const nameNote = checked && checked.name === username.trim() ? checked : null
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  // Say whether the username is free while the user types (after a short pause).
  useEffect(() => {
    const name = username.trim()
    if (!name) return
    const t = setTimeout(() => {
      authApi
        .usernameAvailable(name)
        .then((r) => setChecked({ name, ok: r.available, text: r.available ? 'Available' : (r.reason ?? 'Not available') }))
        .catch(() => undefined)
    }, 350)
    return () => clearTimeout(t)
  }, [username])

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    if (password.length < MIN_PASSWORD) return setError(`Use at least ${MIN_PASSWORD} characters for the password.`)
    if (nameNote && !nameNote.ok) return setError(nameNote.text)
    setBusy(true)
    const { data, error } = await client.auth.signUp({
      email: email.trim(),
      password,
      options: { data: { username: username.trim() }, emailRedirectTo: window.location.origin },
    })
    setBusy(false)
    if (error) return setError(friendly(error.message))
    if (!data.session) onScreen('check_email', email.trim()) // the usual case: the email must be confirmed first
  }

  return (
    <section>
      <Heading sub={cfg.signup_open ? undefined : 'EveryDoc is invite-only for now: use the email you were invited with.'}>Create your account</Heading>
      <GoogleButton client={client} />
      <Or />
      <form className="space-y-4" onSubmit={submit} noValidate>
        <Field label="Email">
          {(id) => <input id={id} type="email" className={input} autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />}
        </Field>
        <Field
          label="Username"
          hint={nameNote && <p className={`text-[0.75rem] ${nameNote.ok ? 'text-muted' : 'text-danger'}`}>{nameNote.text}</p>}
        >
          {(id) => <input id={id} className={input} autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required />}
        </Field>
        <Field label="Password" hint={<p className="text-[0.75rem] text-muted">At least {MIN_PASSWORD} characters.</p>}>
          {(id) => <PasswordInput id={id} className={input} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} required />}
        </Field>
        <Problem message={error} />
        <button className={primary} disabled={busy || !email.trim() || !username.trim() || !password}>
          {busy ? 'Creating account…' : 'Create account'}
        </button>
      </form>
      <p className="mt-6 text-center text-[0.8125rem] text-muted">
        Have an account?{' '}
        <button className="text-accent underline-offset-2 hover:underline" onClick={() => onScreen('sign_in')}>
          Sign in
        </button>
      </p>
    </section>
  )
}

function ForgotForm({ onScreen }: { onScreen: Props['onScreen'] }) {
  const [identifier, setIdentifier] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await authApi.recover(identifier.trim())
      onScreen('reset_sent')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Couldn’t send the email. Try again.')
      setBusy(false)
    }
  }

  return (
    <section>
      <Heading sub="Enter your email or username. We’ll email you a link to choose a new password.">Reset your password</Heading>
      <form className="space-y-4" onSubmit={submit} noValidate>
        <Field label="Email or username">
          {(id) => <input id={id} className={input} autoComplete="username" value={identifier} onChange={(e) => setIdentifier(e.target.value)} required />}
        </Field>
        <Problem message={error} />
        <button className={primary} disabled={busy || !identifier.trim()}>
          {busy ? 'Sending…' : 'Send reset link'}
        </button>
      </form>
      <BackToSignIn onScreen={onScreen} />
    </section>
  )
}

function NewPasswordForm({ client }: { client: SupabaseClient }) {
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (password.length < MIN_PASSWORD) return setError(`Use at least ${MIN_PASSWORD} characters.`)
    setBusy(true)
    const { error } = await client.auth.updateUser({ password })
    if (error) {
      setError(friendly(error.message))
      setBusy(false)
    } // success: Supabase signals USER_UPDATED and the gate opens the app
  }

  return (
    <section>
      <Heading>Choose a new password</Heading>
      <form className="space-y-4" onSubmit={submit} noValidate>
        <Field label="New password" hint={<p className="text-[0.75rem] text-muted">At least {MIN_PASSWORD} characters.</p>}>
          {(id) => <PasswordInput id={id} className={input} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} required />}
        </Field>
        <Problem message={error} />
        <button className={primary} disabled={busy || !password}>
          {busy ? 'Saving…' : 'Save password'}
        </button>
      </form>
    </section>
  )
}

/** Opened from an invite email: Supabase has signed the person in; they choose a username and password to finish. */
function FinishForm({ client, email }: { client: SupabaseClient; email?: string }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    if (password.length < MIN_PASSWORD) return setError(`Use at least ${MIN_PASSWORD} characters for the password.`)
    setBusy(true)
    try {
      await authApi.setUsername(username.trim())
      const { error } = await client.auth.updateUser({ password })
      if (error) throw new AuthError('password', friendly(error.message))
      // success: Supabase signals USER_UPDATED and the gate opens the app
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Couldn’t finish setting up. Try again.')
      setBusy(false)
    }
  }

  return (
    <section>
      <Heading sub={email ? <>You were invited as <b className="text-fg">{email}</b>.</> : undefined}>Finish your account</Heading>
      <form className="space-y-4" onSubmit={submit} noValidate>
        <Field label="Username" hint={<p className="text-[0.75rem] text-muted">You can sign in with this or your email.</p>}>
          {(id) => <input id={id} className={input} autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required />}
        </Field>
        <Field label="Password" hint={<p className="text-[0.75rem] text-muted">At least {MIN_PASSWORD} characters.</p>}>
          {(id) => <PasswordInput id={id} className={input} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} required />}
        </Field>
        <Problem message={error} />
        <button className={primary} disabled={busy || !username.trim() || !password}>
          {busy ? 'Saving…' : 'Finish and open EveryDoc'}
        </button>
      </form>
    </section>
  )
}
