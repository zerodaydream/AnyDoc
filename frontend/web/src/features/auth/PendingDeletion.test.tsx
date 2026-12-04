import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AuthError } from '../../lib/auth'
import { PendingDeletion } from './PendingDeletion'

function show(onRestore: () => Promise<void>, onSignOut = vi.fn()) {
  const qc = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <PendingDeletion until="2026-12-11T10:00:00Z" onRestore={onRestore} onSignOut={onSignOut} />
    </QueryClientProvider>,
  )
  return onSignOut
}

describe('PendingDeletion', () => {
  it('says when the account goes and restores it', async () => {
    const restore = vi.fn(async () => {})
    show(restore)
    expect(screen.getByRole('heading', { name: 'Your account is scheduled for deletion' })).toBeTruthy()
    expect(screen.getByText(/2026/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Restore account' }))
    expect(restore).toHaveBeenCalled()
  })

  it('shows why a restore failed, and can sign out instead', async () => {
    const signOut = show(async () => Promise.reject(new AuthError('rate_limited', 'Too many requests. Try again in a moment.')))
    await userEvent.click(screen.getByRole('button', { name: 'Restore account' }))
    expect((await screen.findByRole('alert')).textContent).toContain('Too many requests')
    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    expect(signOut).toHaveBeenCalled()
  })
})
