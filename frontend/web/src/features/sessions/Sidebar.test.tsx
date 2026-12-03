import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../../lib/api'
import { useUi } from '../../stores/ui'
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

  it('collapses the desktop sidebar when there is no drawer', async () => {
    useUi.setState({ sidebarOpen: true })
    show()
    await userEvent.click(screen.getByRole('button', { name: 'Hide sidebar' }))
    expect(useUi.getState().sidebarOpen).toBe(false)
  })
})
