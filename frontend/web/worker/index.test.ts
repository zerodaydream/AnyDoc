// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest'
import worker, { type Env } from './index'

const assets = { fetch: vi.fn(async () => new Response('<html>app</html>')) }
const env = (origin?: string): Env => ({ ASSETS: assets, API_ORIGIN: origin })

afterEach(() => vi.unstubAllGlobals())

describe('web worker', () => {
  it('serves the app for non-API paths', async () => {
    const res = await worker.fetch(new Request('https://anydoc.dev/chat/123'), env('https://api.test'))
    expect(await res.text()).toBe('<html>app</html>')
  })

  it('passes /api/* to the backend with path, query, method, body and forwarded headers', async () => {
    const upstream = vi.fn<(url: URL, init?: RequestInit) => Promise<Response>>(async () => new Response('ok', { status: 201 }))
    vi.stubGlobal('fetch', upstream)
    const req = new Request('https://anydoc.dev/api/documents?x=1', {
      method: 'POST',
      body: 'file-bytes',
      headers: { Authorization: 'Bearer t', 'CF-Connecting-IP': '203.0.113.7' },
    })
    const res = await worker.fetch(req, env('https://api.test'))
    expect(res.status).toBe(201)
    const [url, init] = upstream.mock.calls[0]
    expect(String(url)).toBe('https://api.test/api/documents?x=1')
    expect(init?.method).toBe('POST')
    expect(await new Response(init?.body).text()).toBe('file-bytes')
    const h = new Headers(init?.headers)
    expect(h.get('Authorization')).toBe('Bearer t')
    expect(h.get('X-Forwarded-Host')).toBe('anydoc.dev')
    expect(h.get('X-Forwarded-Proto')).toBe('https')
    expect(h.get('X-Forwarded-For')).toBe('203.0.113.7')
    expect(init?.redirect).toBe('manual')
  })

  it('sends no body for GET', async () => {
    const upstream = vi.fn<(url: URL, init?: RequestInit) => Promise<Response>>(async () => new Response('[]'))
    vi.stubGlobal('fetch', upstream)
    await worker.fetch(new Request('https://anydoc.dev/api/sessions'), env('https://api.test'))
    expect(upstream.mock.calls[0][1]?.body).toBeUndefined()
  })

  it('says so when API_ORIGIN is missing', async () => {
    const res = await worker.fetch(new Request('https://anydoc.dev/api/sessions'), env())
    expect(res.status).toBe(503)
  })
})
