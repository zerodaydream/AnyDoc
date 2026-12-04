import { captureException, close, flush } from '@sentry/browser'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { startErrorReports } from './sentry'

afterEach(async () => {
  await close()
  vi.unstubAllGlobals()
})

describe('startErrorReports', () => {
  it('sends a scrubbed event: type and frames, no message', async () => {
    const bodies: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init: RequestInit) => {
      bodies.push(String(init.body))
      return new Response('{}', { status: 200 })
    }))
    startErrorReports('https://public@o0.ingest.sentry.io/1')
    captureException(new TypeError('cannot read "Patient Jane Roe, diagnosis: confidential"'))
    await flush(2000)
    const sent = bodies.join('\n')
    expect(sent).toContain('"type":"TypeError"')
    expect(sent).not.toContain('Jane')
  })
})
