import type { ErrorEvent } from '@sentry/browser'
import { describe, expect, it } from 'vitest'
import { route, scrub } from './errors'

describe('error report scrubbing', () => {
  it('replaces share tokens and ids in the page path', () => {
    expect(route('/s/abcDEF123_-xyz7890')).toBe('/s/:token')
    expect(route('/d/3f2c1a9e-7b6d-4c1e-9a8b-112233445566')).toBe('/d/:id')
    expect(route('/profile')).toBe('/profile')
  })

  it('keeps types and frames, drops messages, URL, breadcrumbs, user and extras', () => {
    const secret = 'Patient Jane Roe, diagnosis: confidential'
    const event = scrub({
      type: undefined,
      message: secret,
      exception: { values: [{ type: 'SyntaxError', value: `"${secret}" is not valid JSON`, stacktrace: { frames: [{ function: 'parse', vars: { text: secret } }] } }] },
      request: { url: 'https://everydocai.com/s/tok_SECRET_123456789' },
      breadcrumbs: [{ message: secret }],
      user: { id: 'u1' },
      extra: { text: secret },
    } as ErrorEvent)
    expect(JSON.stringify(event)).not.toContain('Jane')
    expect(JSON.stringify(event)).not.toContain('tok_SECRET')
    expect(event.exception?.values?.[0]).toMatchObject({ type: 'SyntaxError', value: '', stacktrace: { frames: [{ function: 'parse' }] } })
    expect(event.tags?.page).toBeDefined()
    expect(event.user).toEqual({ ip_address: null }) // stops Sentry inferring the IP and a location
  })
})
