import { describe, expect, it, vi } from 'vitest'
import { classifyTransportError, createSourceClient, SourceError } from '../client.js'

const KEY = `liwan_sk_${'k'.repeat(43)}`
const SOURCE = 'https://liwan.example.com'
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
const clientWith = (fetchImpl: typeof fetch, sourceUrl = SOURCE) => createSourceClient({ sourceUrl, key: KEY, fetch: fetchImpl })
/** The failure of a call, as the class a caller stores. */
async function failure(call: Promise<unknown>): Promise<SourceError> {
  try { await call } catch (error) { expect(error).toBeInstanceOf(SourceError); return error as SourceError }
  throw new Error('expected a SourceError')
}
const transport = (name: string, code?: string) => Object.assign(new TypeError('fetch failed'), { name, ...(code ? { cause: Object.assign(new Error(`the request carried ${KEY}`), { code }) } : {}) })

describe('source client requests', () => {
  it('pulls one keyset page with the bearer key, no redirect following and the contract query', async () => {
    const send = vi.fn(async () => json({ items: [{ id: 1 }], total: 1 }))
    const page = await clientWith(send as unknown as typeof fetch).pullPage({ updatedSince: '2026-12-20T10:00:00.000Z', afterId: 7, limit: 200 })
    expect(page).toEqual({ items: [{ id: 1 }], total: 1 })
    const [url, init] = send.mock.calls[0] as unknown as [string, RequestInit]
    expect(new URL(url).pathname).toBe('/api/v1/integration/subscriptions')
    expect(Object.fromEntries(new URL(url).searchParams)).toEqual({ updated_since: '2026-12-20T10:00:00.000Z', after_id: '7', limit: '200' })
    expect(init).toMatchObject({ method: 'GET', redirect: 'manual', headers: { Authorization: `Bearer ${KEY}` } })
    expect(init.signal).toBeInstanceOf(AbortSignal)
  })

  it('pulls one page of paid invoices from its own route with the same query', async () => {
    const send = vi.fn(async () => json({ items: [{ announced_at: 'x' }], total: 3 }))
    expect(await clientWith(send as unknown as typeof fetch).pullPaidInvoices({ updatedSince: '2026-12-20T10:00:00Z', afterId: 7781, limit: 200 })).toEqual({ items: [{ announced_at: 'x' }], total: 3 })
    const [url, init] = send.mock.calls[0] as unknown as [string, RequestInit]
    expect(new URL(url).pathname).toBe('/api/v1/integration/finance/paid-invoices')
    expect(Object.fromEntries(new URL(url).searchParams)).toEqual({ updated_since: '2026-12-20T10:00:00Z', after_id: '7781', limit: '200' })
    expect(init).toMatchObject({ method: 'GET', redirect: 'manual', headers: { Authorization: `Bearer ${KEY}` } })
  })

  it('keeps a path on the source URL', async () => {
    const send = vi.fn(async () => json({ items: [], total: 0 }))
    await clientWith(send as unknown as typeof fetch, 'https://liwan.example.com/base').pullPage({ updatedSince: 'x', afterId: 0, limit: 1 })
    expect(new URL((send.mock.calls[0] as unknown as [string])[0]).pathname).toBe('/base/api/v1/integration/subscriptions')
  })

  it('puts a delivery and a usage report with reported_at beside the body and answers whether it was applied', async () => {
    const send = vi.fn(async () => json({ applied: true, revision: 4 }))
    const client = clientWith(send as unknown as typeof fetch)
    await expect(client.putDelivery('41', { state: 'delivered', workspace_url: 'https://acme.example.com' }, '2026-12-22T09:00:00.000Z')).resolves.toBe(true)
    await expect(client.putUsage('41', { lines: [{ product_code: 'USERS-EXTRA', used: 4, limit: 5 }] }, '2026-12-22T09:01:00.000Z')).resolves.toBe(true)
    const [[deliveryUrl, delivery], [usageUrl, usage]] = send.mock.calls as unknown as [string, RequestInit][]
    expect(new URL(deliveryUrl!).pathname).toBe('/api/v1/integration/subscriptions/41/delivery')
    expect(delivery).toMatchObject({ method: 'PUT', headers: { 'Content-Type': 'application/json' } })
    expect(JSON.parse(delivery!.body as string)).toEqual({ state: 'delivered', workspace_url: 'https://acme.example.com', reported_at: '2026-12-22T09:00:00.000Z' })
    expect(new URL(usageUrl!).pathname).toBe('/api/v1/integration/subscriptions/41/usage')
    expect(JSON.parse(usage!.body as string)).toEqual({ lines: [{ product_code: 'USERS-EXTRA', used: 4, limit: 5 }], reported_at: '2026-12-22T09:01:00.000Z' })
    send.mockResolvedValueOnce(json({ applied: false }))
    await expect(client.putDelivery('41', { state: 'pending' }, '2026-12-22T08:00:00.000Z')).resolves.toBe(false)
  })

  it('refuses a subscription id that is not a plain positive integer before any request', async () => {
    const send = vi.fn()
    for (const id of ['0', '-1', '1/delivery', '01', '', 'abc']) await expect(clientWith(send as unknown as typeof fetch).putUsage(id, { lines: [] }, 'x')).rejects.toThrow('billing_source_subscription_id_invalid')
    expect(send).not.toHaveBeenCalled()
  })

  it('keeps a deadline refusal distinct from success and stale ordering, bound to its configured source', async () => {
    const reply = async () => json({ applied: false, reason: 'delivery_deadline_reached' })
    const first = await clientWith(reply as typeof fetch).putDelivery('41', { state: 'delivered' }, '2026-12-22T09:00:00Z')
    expect(first).toMatchObject({ applied: false, reason: 'delivery_deadline_reached', sourceFingerprint: expect.stringMatching(/^[a-f0-9]{64}$/) })
    expect(first).not.toBe(true)
    expect(first).not.toBe(false)
    const same = await clientWith(reply as typeof fetch).putDelivery('41', { state: 'delivered' }, '2026-12-22T09:00:00Z')
    const other = await clientWith(reply as typeof fetch, 'https://other.example.com').putDelivery('41', { state: 'delivered' }, '2026-12-22T09:00:00Z')
    expect(same).toEqual(first)
    expect(other).not.toEqual(first)
    expect(JSON.stringify(first)).not.toContain(KEY)
    expect(JSON.stringify(first)).not.toContain(SOURCE)
  })

  it.each(['pending', 'failed', 'delivered'] as const)('keeps execution settlement refusal distinct for a %s report', async state => {
    const client = clientWith((async () => json({ applied: false, reason: 'founding_execution_required' })) as typeof fetch)
    await expect(client.putDelivery('41', { state }, '2026-12-22T09:00:00Z')).resolves.toEqual({
      applied: false, reason: 'founding_execution_required', sourceFingerprint: expect.stringMatching(/^[a-f0-9]{64}$/),
    })
    expect((await failure(client.putUsage('41', { lines: [] }, 'x'))).code).toBe('invalid_body')
  })

  it.each([
    { applied: true, revision: 4, reason: 'delivery_deadline_reached' },
    { applied: false, reason: 'unknown_refusal' },
    { applied: false, reason: 'delivery_deadline_reached', revision: 4 },
    { applied: false, revision: 4 },
    { applied: false, reason: null },
    { applied: 'false' },
  ])('rejects an unknown or contradictory delivery response: %j', async body => {
    const client = clientWith((async () => json(body)) as typeof fetch)
    expect((await failure(client.putDelivery('41', { state: 'delivered' }, '2026-12-22T09:00:00Z'))).code).toBe('invalid_body')
  })

  it('rejects the delivery-only terminal response for a pending report or usage', async () => {
    const client = clientWith((async () => json({ applied: false, reason: 'delivery_deadline_reached' })) as typeof fetch)
    expect((await failure(client.putDelivery('41', { state: 'pending' }, 'x'))).code).toBe('invalid_body')
    expect((await failure(client.putUsage('41', { lines: [] }, 'x'))).code).toBe('invalid_body')
  })

  it('gets the logo of a subscription from its own route with the bearer key, and answers the bytes and their type as sent', async () => {
    const send = vi.fn(async () => new Response(Buffer.from([0x89, 0x00, 0xff]), { headers: { 'content-type': 'image/png' } }))
    const address = `${SOURCE}/base/api/v1/integration/subscriptions/41/logo`
    const logo = await clientWith(send as unknown as typeof fetch, `${SOURCE}/base`).getLogo('41', address)
    expect(logo).toEqual({ contentType: 'image/png', bytes: Buffer.from([0x89, 0x00, 0xff]) })
    const [url, init] = send.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(address)
    expect(init).toMatchObject({ method: 'GET', redirect: 'manual' })
    expect(init.headers).toEqual({ Authorization: `Bearer ${KEY}`, Accept: 'image/png, image/jpeg' })
  })

  it('accepts https, and http only on a loopback host, without credentials, query or fragment', () => {
    const ok = (url: string) => () => createSourceClient({ sourceUrl: url, key: KEY })
    expect(ok('https://liwan.example.com')).not.toThrow()
    expect(ok('http://127.0.0.1:8069')).not.toThrow()
    expect(ok('http://localhost:8069/')).not.toThrow()
    for (const url of ['http://liwan.example.com', 'ftp://liwan.example.com', 'nope', 'https://u:p@liwan.example.com', 'https://liwan.example.com/?a=1', 'https://liwan.example.com/#x']) expect(ok(url)).toThrow('billing_source_url_invalid')
  })
})

describe('source client failure classes', () => {
  it.each([[404, 'http_404'], [401, 'http_401'], [429, 'http_429'], [500, 'http_500'], [503, 'http_503']])('answers status %i as %s', async (status, code) => {
    const error = await failure(clientWith((async () => json({ detail: `secret ${KEY}` }, status)) as unknown as typeof fetch).pullPage({ updatedSince: 'x', afterId: 0, limit: 1 }))
    expect(error.code).toBe(code)
    expect(error.message).toBe(code)
  })

  it('answers a redirect as its status, never following it', async () => {
    const send = vi.fn(async () => new Response(null, { status: 302, headers: { location: 'https://elsewhere.example.com' } }))
    expect((await failure(clientWith(send as unknown as typeof fetch).pullPage({ updatedSince: 'x', afterId: 0, limit: 1 }))).code).toBe('http_302')
    expect(send).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['a timeout', transport('TimeoutError'), 'timeout'],
    ['an abort', transport('AbortError'), 'timeout'],
    ['a connect timeout', transport('TypeError', 'UND_ERR_CONNECT_TIMEOUT'), 'timeout'],
    ['a name that does not resolve', transport('TypeError', 'ENOTFOUND'), 'dns'],
    ['a certificate the host does not trust', transport('TypeError', 'UNABLE_TO_VERIFY_LEAF_SIGNATURE'), 'tls'],
    ['a self signed certificate', transport('TypeError', 'DEPTH_ZERO_SELF_SIGNED_CERT'), 'tls'],
    ['a refused connection', transport('TypeError', 'ECONNREFUSED'), 'connect'],
    ['a failure with no code', transport('TypeError'), 'connect'],
  ])('answers %s as %s without its message', async (_label, thrown, code) => {
    const error = await failure(clientWith((async () => { throw thrown }) as unknown as typeof fetch).pullPage({ updatedSince: 'x', afterId: 0, limit: 1 }))
    expect(error.code).toBe(code)
    expect(error.message).not.toContain(KEY)
    expect(JSON.stringify(error)).not.toContain(KEY)
  })

  it('answers a body that is not JSON, or not the shape of the answer, as invalid_body', async () => {
    const page = { updatedSince: 'x', afterId: 0, limit: 1 }
    expect((await failure(clientWith((async () => new Response('<html>')) as unknown as typeof fetch).pullPage(page))).code).toBe('invalid_body')
    expect((await failure(clientWith((async () => json({ items: 'no', total: 1 })) as unknown as typeof fetch).pullPage(page))).code).toBe('invalid_body')
    expect((await failure(clientWith((async () => json({ items: [], total: -1 })) as unknown as typeof fetch).pullPage(page))).code).toBe('invalid_body')
    expect((await failure(clientWith((async () => json({ ok: true })) as unknown as typeof fetch).putDelivery('1', { state: 'pending' }, 'x'))).code).toBe('invalid_body')
    expect((await failure(clientWith((async () => new Response('x', { headers: { 'content-length': '99999999' } })) as unknown as typeof fetch).pullPage(page))).code).toBe('invalid_body')
  })

  it('takes a logo from status 200 only', async () => {
    const error = await failure(clientWith((async () => new Response('x', { status: 203, headers: { 'content-type': 'image/png' } })) as unknown as typeof fetch).getLogo('41', `${SOURCE}/api/v1/integration/subscriptions/41/logo`))
    expect(error.code).toBe('http_203')
  })

  it('stops a request that is waiting when the worker stops', async () => {
    const stop = new AbortController()
    const send = ((_url: string, init: RequestInit) => new Promise((_resolve, reject) => { init.signal!.addEventListener('abort', () => reject(init.signal!.reason)) })) as unknown as typeof fetch
    const client = createSourceClient({ sourceUrl: SOURCE, key: KEY, fetch: send, signal: stop.signal })
    const calls = [client.pullPage({ updatedSince: 'x', afterId: 0, limit: 1 }), client.getLogo('41', `${SOURCE}/api/v1/integration/subscriptions/41/logo`)].map(failure)
    stop.abort()
    for (const error of await Promise.all(calls)) expect(error.code).toBe('timeout')
  })

  it('caps the body as a stream: past the cap the stream is cancelled after the chunk that crossed it', async () => {
    let pulled = 0
    let cancelled = false
    const stream = new ReadableStream<Uint8Array>({
      pull(controller) { pulled++; controller.enqueue(new Uint8Array(1_000_000)) },
      cancel() { cancelled = true },
    })
    const send = (async () => new Response(stream)) as unknown as typeof fetch
    expect((await failure(clientWith(send).pullPage({ updatedSince: 'x', afterId: 0, limit: 1 }))).code).toBe('invalid_body')
    expect(cancelled).toBe(true)
    expect(pulled).toBeLessThan(12)
  })

  it('classifies by names and codes only', () => {
    expect(classifyTransportError(new Error(KEY))).toBe('connect')
    expect(classifyTransportError(undefined)).toBe('connect')
  })
})
