import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../../lib/api'
import { authApi, type Me } from '../../lib/auth'
import { useAccount } from '../../stores/account'
import { useUi } from '../../stores/ui'
import { ProfilePage } from './ProfilePage'

const me: Me = {
  email: 'a@b.co',
  username: null,
  workspace_id: 'w',
  provider: 'supabase',
  plan: { plan: 'pro', status: 'trialing', period_end: null, limits: { questions_per_day: 10 }, usage: { questions_day: 1 } },
  avatar: null,
}

function show() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  return render(
    <QueryClientProvider client={qc}>
      <ProfilePage />
    </QueryClientProvider>,
  )
}

describe('ProfilePage', () => {
  beforeEach(() => useAccount.setState({ me, signOut: vi.fn(async () => {}) }))
  afterEach(() => vi.restoreAllMocks())

  it('shows the account with the initial and an add-picture button', () => {
    show()
    expect(screen.getByText('a@b.co')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Add a profile picture' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull()
  })

  it('sends a support message and clears the box', async () => {
    const send = vi.spyOn(api, 'sendFeedback').mockResolvedValue({ ok: true })
    show()
    await userEvent.click(screen.getByRole('radio', { name: 'Support' }))
    const box = screen.getByRole('textbox', { name: 'Support' })
    await userEvent.type(box, '  Upload stuck  ')
    await userEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(send).toHaveBeenCalledWith('support', 'Upload stuck')
    expect((box as HTMLTextAreaElement).value).toBe('')
  })

  it('shows the support email from the server config', async () => {
    vi.spyOn(authApi, 'config').mockResolvedValue({ provider: 'supabase', supabase_url: '', supabase_anon_key: '', signup_open: false, support_email: 'help@x.co' })
    show()
    const link = await screen.findByRole('link', { name: 'help@x.co' })
    expect(link.getAttribute('href')).toBe('mailto:help@x.co')
  })

  it('deletes the account only after the word "delete" is typed, then marks it pending', async () => {
    const signOut = vi.fn(async () => {})
    useAccount.setState({ me, signOut })
    const remove = vi.spyOn(authApi, 'deleteAccount').mockResolvedValue('2026-12-11T10:00:00Z')
    show()
    await userEvent.click(screen.getByRole('button', { name: 'Delete account' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete your account?' })
    const confirm = () => within(dialog).getByRole('button', { name: 'Delete account' }) as HTMLButtonElement
    expect(confirm().disabled).toBe(true)
    await userEvent.type(within(dialog).getByLabelText(/to confirm/), 'delet')
    expect(confirm().disabled).toBe(true)
    await userEvent.type(within(dialog).getByLabelText(/to confirm/), 'e')
    await userEvent.click(confirm())
    expect(remove).toHaveBeenCalledWith('delete')
    expect(useAccount.getState().me?.deletion_scheduled_for).toBe('2026-12-11T10:00:00Z') // AuthGate takes over
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('has no danger zone in local mode (no account to delete)', () => {
    useAccount.setState({ me: null, signOut: null })
    show()
    expect(screen.queryByRole('heading', { name: 'Danger zone' })).toBeNull()
  })

  it('Back returns to where the reader was', async () => {
    useUi.setState({ profile: true })
    show()
    await userEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(useUi.getState().profile).toBe(false)
  })
})
