import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { api } from '../../lib/api'
import { useUi } from '../../stores/ui'
import { BlockedFileDialog, REFUSED } from './BlockedFileDialog'

describe('BlockedFileDialog', () => {
  it('covers every refusal the server deletes: pictures, malware, unscannable', () => {
    expect([...REFUSED].sort()).toEqual(['content_blocked', 'malware_found', 'scan_incomplete'])
  })

  it('shows the reason and deletes the conversation when closed', async () => {
    const del = vi.spyOn(api, 'deleteSession').mockResolvedValue({ document_deleted: true })
    const open = vi.fn()
    useUi.setState({ openSession: open })
    render(
      <QueryClientProvider client={new QueryClient()}>
        <BlockedFileDialog sessionId="s1" message="This file can’t be uploaded." />
      </QueryClientProvider>,
    )
    expect(screen.getByRole('dialog').textContent).toContain('This file can’t be uploaded.')
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    await waitFor(() => expect(open).toHaveBeenCalledWith(null, { force: true }))
    expect(del).toHaveBeenCalledWith('s1')
  })
})
