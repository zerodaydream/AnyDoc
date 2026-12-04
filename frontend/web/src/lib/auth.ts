import type { Session, SupabaseClient } from '@supabase/supabase-js'

/** GET /api/auth/config: which sign-in this server uses. Supabase values are public (anon key, project URL). */
export type AuthConfig = {
  provider: 'local' | 'supabase'
  supabase_url: string
  supabase_anon_key: string
  signup_open: boolean
  support_email?: string // from config.json CORE.SUPPORT_EMAIL; empty hides it
  deletion_grace_days?: number // a deleted account can be restored for this many days
}
/** The account's plan (backend billing/plans.py); limits null = unlimited. */
export type Plan = {
  plan: 'free' | 'pro' | 'local'
  status: string // free | trialing | active | past_due | canceled | local
  period_end: string | null
  limits: Record<string, number | boolean | string[] | null>
  usage: Record<string, number>
  models: string[] | null // the only models this plan may pick; null = all
}
export type Me = {
  email: string | null
  username: string | null
  workspace_id: string
  provider: string
  plan: Plan
  avatar?: string | null
  deletion_scheduled_for?: string | null // set while the account is locked, pending deletion
}

/** How the page was opened, read before Supabase consumes the URL: an invite link, or a link that failed. */
export const arrival = readArrival(typeof location === 'undefined' ? '' : location.hash)

export function readArrival(hash: string): { type: string | null; error: string | null } {
  const p = new URLSearchParams(hash.replace(/^#/, ''))
  const error = p.get('error_description') ?? p.get('error')
  return { type: p.get('type'), error: error ? linkError(p.get('error_code'), error) : null }
}

function linkError(code: string | null, text: string): string {
  if (code === 'otp_expired') return 'That link has expired or was already used. Ask for a new one.'
  return text.replace(/\+/g, ' ')
}

let client: SupabaseClient | null = null
let clientPromise: Promise<SupabaseClient> | null = null
let token: string | null = null
const signedOut = new Set<() => void>()

/**
 * The Supabase client, created once (loaded only when the server uses Supabase, so local builds never fetch it).
 * The promise is shared so concurrent callers can't each create a client that refreshes the same single-use token.
 */
export function supabaseClient(cfg: AuthConfig): Promise<SupabaseClient> {
  clientPromise ??= import('@supabase/supabase-js').then(
    ({ createClient }) =>
      (client = createClient(cfg.supabase_url, cfg.supabase_anon_key, { auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true } })),
    (err: unknown) => {
      clientPromise = null // a failed chunk load may succeed next time
      throw err
    },
  )
  return clientPromise
}

export function setToken(t: string | null) {
  token = t
}

/** The signed-in user's access token (null when signed out or running locally), for a WebSocket's first message. */
export function currentToken(): string | null {
  return token
}

export function onSignedOut(cb: () => void): () => void {
  signedOut.add(cb)
  return () => signedOut.delete(cb)
}

function withAuth(init: RequestInit): RequestInit {
  if (!token) return init
  const headers = new Headers(init.headers)
  headers.set('Authorization', `Bearer ${token}`)
  return { ...init, headers }
}

/** fetch with the signed-in user's bearer token. A 401 refreshes the session once and retries; a second 401 signs out. */
export async function authFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const res = await fetch(input, withAuth(init))
  if (res.status !== 401 || !client || init.body instanceof ReadableStream) return res
  const { data } = await client.auth.refreshSession()
  if (!data.session) {
    signedOut.forEach((cb) => cb())
    return res
  }
  token = data.session.access_token
  const again = await fetch(input, withAuth(init))
  if (again.status === 401) signedOut.forEach((cb) => cb())
  return again
}

export class AuthError extends Error {
  code: string
  constructor(code: string, message: string) {
    super(message)
    this.code = code
  }
}

async function errorOf(res: Response): Promise<AuthError> {
  const body = await res.json().catch(() => null)
  return new AuthError(body?.error?.code ?? `http_${res.status}`, body?.error?.message ?? 'Something went wrong. Try again.')
}

export const authApi = {
  config: async (): Promise<AuthConfig> => {
    const res = await fetch('/api/auth/config')
    if (!res.ok) throw await errorOf(res)
    return res.json() as Promise<AuthConfig>
  },
  /** Copy the session into the httpOnly media cookie and return the account. 403 not_invited is thrown as AuthError. */
  startSession: async (session: Session): Promise<Me> => {
    token = session.access_token
    const res = await fetch('/api/auth/session', { method: 'POST', headers: { Authorization: `Bearer ${session.access_token}` } })
    if (!res.ok) throw await errorOf(res)
    return res.json() as Promise<Me>
  },
  logout: () => fetch('/api/auth/logout', { method: 'POST' }).catch(() => undefined),
  /** Username + password, signed in by the server (the email behind a username never reaches the browser). */
  usernameSignIn: async (identifier: string, password: string): Promise<{ access_token: string; refresh_token: string }> => {
    const res = await fetch('/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ identifier, password }) })
    if (!res.ok) throw await errorOf(res)
    return res.json() as Promise<{ access_token: string; refresh_token: string }>
  },
  recover: async (identifier: string): Promise<void> => {
    const res = await fetch('/api/auth/recover', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ identifier }) })
    if (!res.ok) throw await errorOf(res)
  },
  usernameAvailable: async (name: string): Promise<{ available: boolean; reason: string | null }> => {
    const res = await fetch(`/api/auth/username-available?name=${encodeURIComponent(name)}`)
    if (!res.ok) throw await errorOf(res)
    return res.json() as Promise<{ available: boolean; reason: string | null }>
  },
  me: async (): Promise<Me> => {
    const res = await authFetch('/api/me')
    if (!res.ok) throw await errorOf(res)
    return res.json() as Promise<Me>
  },
  /** Locks the account and schedules its deletion; `confirm` must be the word the user typed. Returns the date. */
  deleteAccount: async (confirm: string): Promise<string> => {
    const res = await authFetch('/api/account/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm }) })
    if (!res.ok) throw await errorOf(res)
    return ((await res.json()) as { deletion_scheduled_for: string }).deletion_scheduled_for
  },
  restoreAccount: async (): Promise<void> => {
    const res = await authFetch('/api/account/restore', { method: 'POST' })
    if (!res.ok) throw await errorOf(res)
  },
  setUsername: async (username: string): Promise<Me> => {
    const res = await authFetch('/api/me/username', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username }) })
    if (!res.ok) throw await errorOf(res)
    return res.json() as Promise<Me>
  },
}

/** Supabase's own error messages, in EveryDoc's voice. */
export function friendly(message: string): string {
  const m = message.toLowerCase()
  if (m.includes('invalid login credentials')) return 'Wrong email or password.'
  if (m.includes('email not confirmed')) return 'Confirm your email first: open the link we sent you.'
  if (m.includes('user already registered')) return 'This email already has an account. Sign in instead.'
  if (m.includes('password should be')) return 'Use a longer password (at least 8 characters).'
  if (m.includes('email rate limit')) return 'EveryDoc has sent too many emails this hour. Try again later, or continue with Google.'
  if (m.includes('rate limit') || m.includes('too many')) return 'Too many attempts. Wait a few minutes and try again.'
  return message
}
