import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { authFetch, setToken, supabaseClient, type AuthConfig } from '../../lib/auth'
import { useAccount } from '../../stores/account'
import { useUi } from '../../stores/ui'
import { AuthGate } from './AuthGate'
import { PasswordStrength } from './PasswordStrength'
import { strength } from './passwordRules'

const session = (t = 'tok-1') => ({ access_token: t, refresh_token: 'r', user: { email: 'ada@example.com' } })

// A stand-in Supabase client: records calls, lets a test fire auth events.
const fake = vi.hoisted(() => {
  const state: { listener: ((e: string, s: unknown) => void) | null } = { listener: null }
  const auth = {
    onAuthStateChange: vi.fn((cb: (e: string, s: unknown) => void) => {
      state.listener = cb
      return { data: { subscription: { unsubscribe: vi.fn() } } }
    }),
    signInWithPassword: vi.fn(),
    setSession: vi.fn(),
    signOut: vi.fn(async () => ({ error: null })),
    refreshSession: vi.fn(),
    signInWithOAuth: vi.fn(async () => ({ error: null })),
    signUp: vi.fn(),
    updateUser: vi.fn(),
  }
  return { state, auth }
})
vi.mock('@supabase/supabase-js', () => ({ createClient: vi.fn(() => ({ auth: fake.auth })) }))

const SUPA: AuthConfig = { provider: 'supabase', supabase_url: 'https://p.supabase.co', supabase_anon_key: 'anon', signup_open: false }
const ME = { email: 'ada@example.com', username: 'ada', workspace_id: 'w1', provider: 'supabase' }

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

let routes: Record<string, (init?: RequestInit) => Response>
const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
  const key = `${init?.method ?? 'GET'} ${url.split('?')[0]}`
  const h = routes[key]
  if (!h) throw new Error(`unexpected ${key}`)
  return h(init)
})

const fire = (event: string, s: unknown) => fake.state.listener?.(event, s)
const wrap = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AuthGate>
        <p>the app</p>
      </AuthGate>
    </QueryClientProvider>,
  )

beforeEach(() => {
  routes = {
    'GET /api/auth/config': () => json(200, SUPA),
    'POST /api/auth/session': () => json(200, ME),
    'POST /api/auth/logout': () => new Response(null, { status: 204 }),
  }
  vi.stubGlobal('fetch', fetchMock)
  setToken(null)
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  useAccount.setState({ me: null, signOut: null })
})

describe('auth gate', () => {
  it('local mode opens the app with no sign-in', async () => {
    routes['GET /api/auth/config'] = () => json(200, { provider: 'local', supabase_url: '', supabase_anon_key: '', signup_open: false })
    wrap()
    expect(await screen.findByText('the app')).toBeInTheDocument()
    expect(fake.auth.onAuthStateChange).not.toHaveBeenCalled()
  })

  it('no session shows sign-in; a session starts the media cookie and opens the app', async () => {
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('INITIAL_SESSION', null)
    expect(await screen.findByRole('heading', { name: 'Sign in to EveryDoc' })).toBeInTheDocument()
    expect(screen.queryByText('the app')).toBeNull()

    fire('SIGNED_IN', session())
    expect(await screen.findByText('the app')).toBeInTheDocument()
    const call = fetchMock.mock.calls.find(([u]) => u === '/api/auth/session')!
    expect(new Headers(call[1]!.headers).get('Authorization')).toBe('Bearer tok-1')
    expect(useAccount.getState().me).toEqual(ME)
  })

  it('an account pending deletion sees the restore screen; restoring opens the app', async () => {
    routes['POST /api/auth/session'] = () => json(200, { ...ME, deletion_scheduled_for: '2026-12-11T10:00:00Z' })
    routes['POST /api/account/restore'] = () => json(200, { deletion_scheduled_for: null })
    routes['GET /api/me'] = () => json(200, ME)
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('SIGNED_IN', session())
    expect(await screen.findByRole('heading', { name: 'Your account is scheduled for deletion' })).toBeInTheDocument()
    expect(screen.queryByText('the app')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Restore account' }))
    expect(await screen.findByText('the app')).toBeInTheDocument()
    expect(useAccount.getState().me).toEqual(ME)
  })

  it('an uninvited account sees the invite-only notice, not the app', async () => {
    routes['POST /api/auth/session'] = () => json(403, { error: { code: 'not_invited', message: 'no' } })
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('SIGNED_IN', session())
    expect(await screen.findByRole('heading', { name: 'You’re not on the list yet' })).toBeInTheDocument()
    expect(screen.getByText('ada@example.com')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Use another account' }))
    expect(fake.auth.signOut).toHaveBeenCalled()
  })

  it('an email signs in with Supabase directly', async () => {
    fake.auth.signInWithPassword.mockResolvedValue({ error: null })
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('INITIAL_SESSION', null)
    const who = await screen.findByLabelText('Email or username')
    fireEvent.change(who, { target: { value: 'ada@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(fake.auth.signInWithPassword).toHaveBeenCalledWith({ email: 'ada@example.com', password: 'pw' }))
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/auth/login')).toBe(false)
  })

  it('a username signs in through the server, which never returns the email', async () => {
    fake.auth.setSession.mockResolvedValue({ error: null })
    routes['POST /api/auth/login'] = () => json(200, { access_token: 'a', refresh_token: 'b' })
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('INITIAL_SESSION', null)
    fireEvent.change(await screen.findByLabelText('Email or username'), { target: { value: 'ada' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(fake.auth.setSession).toHaveBeenCalledWith({ access_token: 'a', refresh_token: 'b' }))
    const login = fetchMock.mock.calls.find(([u]) => u === '/api/auth/login')!
    expect(JSON.parse(login[1]!.body as string)).toEqual({ identifier: 'ada', password: 'pw' })
  })

  it('a wrong username or password says so', async () => {
    routes['POST /api/auth/login'] = () => json(401, { error: { code: 'bad_credentials', message: 'Wrong username or password.' } })
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('INITIAL_SESSION', null)
    fireEvent.change(await screen.findByLabelText('Email or username'), { target: { value: 'ada' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'nope' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Wrong username or password.')
  })

  it('forgot password always confirms, whether or not the account exists', async () => {
    routes['POST /api/auth/recover'] = () => new Response(null, { status: 204 })
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('INITIAL_SESSION', null)
    fireEvent.click(await screen.findByRole('button', { name: 'Forgot password?' }))
    fireEvent.change(screen.getByLabelText('Email or username'), { target: { value: 'ghost' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send reset link' }))
    expect(await screen.findByText(/If an account matches/)).toBeInTheDocument()
  })

  it('a reset link opens "choose a new password" even though Supabase also reports a session', async () => {
    fake.auth.updateUser.mockResolvedValue({ error: null })
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('PASSWORD_RECOVERY', session())
    fire('INITIAL_SESSION', session())
    expect(await screen.findByRole('heading', { name: 'Choose a new password' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'short' } })
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'short' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('at least 8 characters, with a lowercase letter, an uppercase letter and a symbol')
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'longenough' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }))
    expect(screen.getByRole('alert')).toHaveTextContent('uppercase')
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'Long enough pw!' } })
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'Long enough pw?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }))
    expect(screen.getByRole('alert')).toHaveTextContent('The passwords don’t match.')
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'Long enough pw!' } })
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'Long enough pw!' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }))
    await waitFor(() => expect(fake.auth.updateUser).toHaveBeenCalledWith({ password: 'Long enough pw!' }))
    fire('USER_UPDATED', session())
    expect(await screen.findByText('the app')).toBeInTheDocument()
  })

  it('sign-up sends the username along and asks to confirm the email', async () => {
    fake.auth.signUp.mockResolvedValue({ data: { session: null }, error: null })
    routes['GET /api/auth/username-available'] = () => json(200, { available: true, reason: null })
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('INITIAL_SESSION', null)
    fireEvent.click(await screen.findByRole('button', { name: 'Create an account' }))
    expect(screen.getByText(/invite-only/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@example.com' } })
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'newbie' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Long enough pw!' } })
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'Long enough pw!' } })
    expect(await screen.findByText('Available')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    await waitFor(() =>
      expect(fake.auth.signUp).toHaveBeenCalledWith({
        email: 'new@example.com',
        password: 'Long enough pw!',
        options: { data: { username: 'newbie' }, emailRedirectTo: window.location.origin },
      }),
    )
    expect(await screen.findByText('new@example.com')).toBeInTheDocument()
  })

  it('a taken username stops sign-up even when submitted before the live check answers', async () => {
    routes['GET /api/auth/username-available'] = () => json(200, { available: false, reason: 'That username is taken.' })
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('INITIAL_SESSION', null)
    fireEvent.click(await screen.findByRole('button', { name: 'Create an account' }))
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@example.com' } })
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'ada' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Long enough pw!' } })
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'Long enough pw!' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('That username is taken.')
    expect(fake.auth.signUp).not.toHaveBeenCalled()
  })
})

describe('supabaseClient', () => {
  it('creates one client for concurrent callers (StrictMode runs the gate effect twice)', async () => {
    vi.resetModules()
    const { supabaseClient: fresh } = await import('../../lib/auth')
    const { createClient } = await import('@supabase/supabase-js')
    const [a, b] = await Promise.all([fresh(SUPA), fresh(SUPA)])
    expect(a).toBe(b)
    expect(createClient).toHaveBeenCalledOnce()
  })
})

describe('authFetch', () => {
  it('sends the bearer token, refreshes once on 401 and retries', async () => {
    await supabaseClient(SUPA)
    setToken('old')
    fake.auth.refreshSession.mockResolvedValue({ data: { session: session('new') } })
    let n = 0
    routes['GET /api/documents'] = (init) => {
      n += 1
      const auth = new Headers(init?.headers).get('Authorization')
      return auth === 'Bearer new' ? json(200, []) : json(401, {})
    }
    const res = await authFetch('/api/documents')
    expect(res.status).toBe(200)
    expect(n).toBe(2)
  })
})

describe('links from emails', () => {
  async function freshGate(hash: string) {
    history.replaceState(null, '', `/${hash}`)
    vi.resetModules()
    const { AuthGate: Gate } = await import('./AuthGate')
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Gate>
          <p>the app</p>
        </Gate>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
  }
  afterEach(() => history.replaceState(null, '', '/'))

  it('an invite link asks for a username and password, then opens the app', async () => {
    fake.auth.updateUser.mockResolvedValue({ error: null })
    routes['POST /api/me/username'] = () => json(200, { ...ME, username: 'grace' })
    await freshGate('#access_token=x&type=invite')
    fire('SIGNED_IN', session())
    expect(await screen.findByRole('heading', { name: 'Finish your account' })).toBeInTheDocument()
    expect(screen.getByText('ada@example.com')).toBeInTheDocument()
    expect(screen.queryByText('the app')).toBeNull()
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'grace' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Long enough pw!' } })
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'Long enough pw!' } })
    fireEvent.click(screen.getByRole('button', { name: 'Finish and open EveryDoc' }))
    await waitFor(() => expect(fake.auth.updateUser).toHaveBeenCalledWith({ password: 'Long enough pw!' }))
    const set = fetchMock.mock.calls.find(([u]) => u === '/api/me/username')!
    expect(JSON.parse(set[1]!.body as string)).toEqual({ username: 'grace' })
    fire('USER_UPDATED', session())
    expect(await screen.findByText('the app')).toBeInTheDocument()
  })

  it('a taken username keeps the invitee on the finish step', async () => {
    routes['POST /api/me/username'] = () => json(409, { error: { code: 'username_taken', message: 'That username is taken.' } })
    await freshGate('#access_token=x&type=invite')
    fire('SIGNED_IN', session())
    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'taken' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Long enough pw!' } })
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'Long enough pw!' } })
    fireEvent.click(screen.getByRole('button', { name: 'Finish and open EveryDoc' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('That username is taken.')
    expect(fake.auth.updateUser).not.toHaveBeenCalled()
  })

  it('an invalid username (e.g. an autofilled email) is flagged under the username field', async () => {
    const reason = 'Use 3–30 letters, digits, dots, dashes or underscores, starting with a letter or digit.'
    routes['GET /api/auth/username-available'] = () => json(200, { available: false, reason })
    await freshGate('#access_token=x&type=invite')
    fire('SIGNED_IN', session())
    expect(await screen.findByText('You can sign in with this or your email.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'ada@example.com' } })
    const note = await screen.findByText(reason)
    expect(note.closest('div')).toContainElement(screen.getByLabelText('Username'))
  })

  it('an expired link says so on the sign-in screen', async () => {
    await freshGate('#error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid+or+has+expired')
    fire('INITIAL_SESSION', null)
    expect(await screen.findByRole('alert')).toHaveTextContent('That link has expired or was already used')
    expect(location.hash).toBe('')
  })
})

describe('auth screen', () => {
  it('has the light / dark switch', async () => {
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('INITIAL_SESSION', null)
    const before = useUi.getState().theme
    fireEvent.click(await screen.findByRole('button', { name: before === 'dark' ? 'Light theme' : 'Dark theme' }))
    expect(useUi.getState().theme).not.toBe(before)
  })

  it('shows why a session could not start instead of a silent sign-in page', async () => {
    routes['POST /api/auth/session'] = () => json(401, { error: { code: 'bad_token', message: 'Sign in again.' } })
    wrap()
    await waitFor(() => expect(fake.state.listener).not.toBeNull())
    fire('SIGNED_IN', session())
    expect(await screen.findByRole('alert')).toHaveTextContent('Sign in again.')
  })
})

describe('password field', () => {
  it('starts hidden with a closed eye; clicking opens the eye and shows the password', async () => {
    const { PasswordInput } = await import('./PasswordInput')
    render(<PasswordInput aria-label="Secret" defaultValue="hunter22" />)
    const field = screen.getByLabelText('Secret')
    expect(field).toHaveAttribute('type', 'password')
    const eye = screen.getByRole('button', { name: 'Show password' })
    expect(eye).toHaveAttribute('aria-pressed', 'false')
    expect(eye.querySelector('[data-eye="closed"]')).not.toBeNull()
    fireEvent.click(eye)
    expect(field).toHaveAttribute('type', 'text')
    const open = screen.getByRole('button', { name: 'Hide password' })
    expect(open.querySelector('[data-eye="open"] circle')).not.toBeNull()
    fireEvent.click(open)
    expect(field).toHaveAttribute('type', 'password')
  })

  it('names the email limit plainly', async () => {
    const { friendly } = await import('../../lib/auth')
    expect(friendly('email rate limit exceeded')).toMatch(/too many emails this hour/)
  })
})

describe('password strength', () => {
  it('climbs from Bad to Very strong, staying below Fair until every rule is met', () => {
    expect(strength('abc')).toBe(0)
    expect(strength('abcdefgh')).toBe(0)
    expect(strength('Abcdefgh')).toBe(1)
    expect(strength('Abcdefg!')).toBe(2)
    expect(strength('Abcdefg!1')).toBe(3)
    expect(strength('Abcdefghijk!1')).toBe(4)
  })

  it('shows the level and ticks each rule as it is met', () => {
    const { rerender } = render(<PasswordStrength password="" />)
    expect(screen.getByRole('meter')).toHaveAttribute('aria-valuetext', 'Empty')
    rerender(<PasswordStrength password="abc" />)
    expect(screen.getByText('Bad')).toBeInTheDocument()
    expect(screen.getByText('Lowercase')).toHaveClass('text-success')
    expect(screen.getByText('Uppercase')).toHaveClass('text-muted')
    rerender(<PasswordStrength password="Abcdefghijk!1" />)
    expect(screen.getByRole('meter')).toHaveAttribute('aria-valuetext', 'Very strong')
  })
})
