import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { DocumentOut } from '../../lib/api'
import { ProcessingState } from './ProcessingState'

const doc: DocumentOut = {
  id: 'd1', title: 'scan', filename: 'scan.pdf', format: 'pdf', size_bytes: 1, page_count: 40, extent: '40 pages',
  version: 1, status: 'processing', progress: 0.2, stage_detail: 'Reading the file', error: null,
  file_url: '/f', renditions_url: null, created_at: '2026-11-30T00:00:00Z',
}
const view = (d: DocumentOut) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ProcessingState doc={d} />
    </QueryClientProvider>,
  )

describe('ProcessingState', () => {
  it('shows what reading is doing now, from extraction progress', () => {
    view({ ...doc, stage_detail: 'Reading scanned page 7 of 40' })
    expect(screen.getByText(/Reading the file/).textContent).toBe('Reading the file · Reading scanned page 7 of 40')
  })

  it('falls back to the file size before the first report', () => {
    view(doc)
    expect(screen.getByText(/Reading the file/).textContent).toBe('Reading the file (40 pages)')
  })
})
