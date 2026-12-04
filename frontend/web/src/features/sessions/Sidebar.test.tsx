import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../../lib/api'
import type { Me } from '../../lib/auth'
import { useAccount } from '../../stores/account'
import { useUi } from '../../stores/ui'
import { usePlansDialog } from '../plans/plan'
import { Sidebar } from './Sidebar'

function show(onClose?: () => void) {
  vi.spyOn(api, 'sessions').mockResolvedValue([])
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <Sidebar onClose={onClose} />
    </QueryClientProvider>,
  )
}

describe('Sidebar hide button', () => {
  afterEach(() => vi.restoreAllMocks())

  it('closes the phone drawer and leaves the desktop setting alone', async () => {
    useUi.setState({ sidebarOpen: true })
    const onClose = vi.fn()
    show(onClose)
    await userEvent.click(screen.getByRole('button', { name: 'Hide sidebar' }))
    expect(onClose).toHaveBeenCalledOnce()
    expect(useUi.getState().sidebarOpen).toBe(true)
  })

  it('the logo opens a new conversation', async () => {
    useUi.setState({ sessionId: 's1', profile: true })
    const onNavigate = vi.fn()
    vi.spyOn(api, 'sessions').mockResolvedValue([])
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Sidebar onNavigate={onNavigate} />
      </QueryClientProvider>,
    )
    await userEvent.click(screen.getByRole('button', { name: 'EveryDoc AI: new conversation' }))
    expect(useUi.getState()).toMatchObject({ sessionId: null, profile: false })
    expect(onNavigate).toHaveBeenCalledOnce()
  })

  it('collapses the desktop sidebar when there is no drawer', async () => {
    useUi.setState({ sidebarOpen: true })
    show()
    await userEvent.click(screen.getByRole('button', { name: 'Hide sidebar' }))
    expect(useUi.getState().sidebarOpen).toBe(false)
  })
})

describe('Sidebar account row', () => {
  const me: Me = {
    email: 'a@b.co',
    username: 'ana',
    workspace_id: 'w',
    provider: 'supabase',
    plan: { plan: 'pro', status: 'active', period_end: null, limits: { questions_per_day: 100 }, usage: { questions_day: 0 }, models: null },
  }
  afterEach(() => {
    vi.restoreAllMocks()
    useAccount.setState({ me: null, signOut: null })
  })

  it('opens plans from the meter and the profile from the rest of the row, never both', async () => {
    useAccount.setState({ me, signOut: async () => {} })
    useUi.setState({ profile: false })
    usePlansDialog.setState({ open: false })
    show()
    await userEvent.click(screen.getByTestId('plan'))
    expect(usePlansDialog.getState().open).toBe(true)
    expect(useUi.getState().profile).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Open profile' }))
    expect(useUi.getState().profile).toBe(true)
  })
})
