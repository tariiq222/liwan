import { fetchWithEvent, type H3Event } from 'h3'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CUSTOMER_AGREEMENT_FLOWS } from '@liwan/commercial-contracts/testing'
import { useSubscriptionApi } from '../useSubscription'

// Plain vitest has no `@` alias: point the composable's alias imports at their real files.
vi.mock('@/utils/customerCapabilities', async () => import('../../utils/customerCapabilities'))
vi.mock('@/utils/subscription', async () => import('../../utils/subscription'))
vi.mock('@/utils/cardPayment', async () => import('../../utils/cardPayment'))
vi.mock('@/composables/setup/useSetupProgress', async () => import('../setup/useSetupProgress'))

/** What the edge puts on a tenant page request behind release routing: the session, the tenant proof and the release pin. */
const PAGE_REQUEST_HEADERS = {
  cookie: 'session_id=abc',
  host: 'acme.liwan.test',
  'x-liwan-proxy-token': 'proxy-token',
  'x-liwan-tenant-revision': '7',
  'x-liwan-release-pool': 'blue',
  'x-liwan-release-revision': '12',
  'x-liwan-release-fence': '3',
  'x-liwan-release-admission': 'admission-1',
}

/** `useRequestFetch` as Nuxt answers it while rendering on the server: h3 sends the page request's own headers along. */
function serverRequestFetch(transport: (path: string, init: { headers: Record<string, string> }) => Promise<unknown>) {
  const event = { node: { req: { headers: PAGE_REQUEST_HEADERS } }, context: {} } as unknown as H3Event
  return (path: string, init?: RequestInit) => fetchWithEvent(event, path, init, { fetch: transport as never })
}

afterEach(() => vi.unstubAllGlobals())

type Headers = { headers?: Record<string, string> }
/** The browser's live cookie jar as `document.cookie` answers it; `jar.value` is what the browser holds right now. */
function browserCookies(value = '') {
  const jar = { value }
  vi.stubGlobal('document', { get cookie() { return jar.value } })
  return jar
}
const refusal = (status: number, code: string) => ({ statusCode: status, data: { statusCode: status, data: { code } } })
const csrfHeaders = (transport: { mock: { calls: Array<[string, Headers]> } }) => transport.mock.calls.map(([, init]) => init.headers?.['x-liwan-csrf'])

describe('useSubscriptionApi', () => {
  it('sends a change request with the write token and accepts only the contract receipt', async () => {
    const receipt = { id: '6f1c1f4e-6f0e-4a55-9a52-2d1d3b8f5a10', status: 'contacted', created_at: '2026-12-19T00:00:00.000Z' }
    const transport = vi.fn(async (_path: string, _init: Headers & { method?: string }) => receipt as unknown)
    browserCookies('__Host-liwan_csrf=csrf-token')
    vi.stubGlobal('useRequestFetch', () => transport)
    const body = { idempotency_key: '0d4f3137-2e8a-4e0e-9b6e-6c1b2a9c3d11', topics: ['apps' as const], message: 'x', lang: 'ar' as const }
    // A replay answers the lead as it is now, so its status is any lead status, not only `new`.
    expect(await useSubscriptionApi().requestChange(body)).toEqual(receipt)
    expect(transport).toHaveBeenCalledWith('/api/commercial/v1/change-request', expect.objectContaining({ method: 'POST', body, headers: { 'x-liwan-csrf': 'csrf-token' } }))
    transport.mockResolvedValueOnce({ id: receipt.id, status: 'new', created_at: receipt.created_at, price: 100 })
    await expect(useSubscriptionApi().requestChange(body)).rejects.toThrow()
  })
  it('reads the subscription through the page request on the server, so the release pin reaches the BFF', async () => {
    const transport = vi.fn(async (_path: string, _init: { headers: Record<string, string> }) => ({ state: 'trialing' }))
    const useCookie = vi.fn()
    vi.stubGlobal('useRequestFetch', () => serverRequestFetch(transport))
    vi.stubGlobal('useCookie', useCookie)
    expect(await useSubscriptionApi().subscription()).toEqual({ state: 'trialing' })
    expect(transport).toHaveBeenCalledTimes(1)
    const [path, init] = transport.mock.calls[0]!
    expect(path).toBe('/api/commercial/v1/subscription')
    expect(init.headers).toEqual(PAGE_REQUEST_HEADERS)
    expect(useCookie).not.toHaveBeenCalled()
  })
  it('registers no cookie watcher when created or when reading, and adds the live cookie token to a write only', async () => {
    const transport = vi.fn(async (_path: string, _init: Headers) => ({ state: 'applying' }))
    const useCookie = vi.fn()
    browserCookies('a=1; __Host-liwan_csrf=csrf%2Dtoken; b=2')
    vi.stubGlobal('useRequestFetch', () => transport)
    vi.stubGlobal('useCookie', useCookie)
    const api = useSubscriptionApi()
    await api.subscription()
    expect(useCookie).not.toHaveBeenCalled()
    await api.resumeSubscription()
    expect(useCookie).not.toHaveBeenCalled()
    expect(transport.mock.calls.map(([path, init]) => [path, init.headers])).toEqual([
      ['/api/commercial/v1/subscription', undefined],
      ['/api/commercial/v1/subscription/resume', { 'x-liwan-csrf': 'csrf-token' }],
    ])
  })
  it('follows the browser cookie as it appears, changes and is removed, with no cookie ref to update', async () => {
    const transport = vi.fn(async (_path: string, _init: Headers) => ({ state: 'applying' }))
    const bootstrap = vi.fn(async (_path: string) => ({ token: `issued-${bootstrap.mock.calls.length}` }))
    const jar = browserCookies('')
    vi.stubGlobal('useRequestFetch', () => transport)
    vi.stubGlobal('$fetch', bootstrap)
    const api = useSubscriptionApi()
    await api.resumeSubscription()             // no cookie: asks, uses the answered token
    jar.value = '__Host-liwan_csrf=issued-1'
    await api.resumeSubscription()             // cookie appeared: used, no new request
    jar.value = '__Host-liwan_csrf=changed'
    await api.resumeSubscription()             // cookie changed: the new value wins
    jar.value = ''
    await api.resumeSubscription()             // browser dropped it: asked again
    expect(bootstrap).toHaveBeenCalledTimes(2)
    expect(csrfHeaders(transport)).toEqual(['issued-1', 'issued-1', 'changed', 'issued-2'])
  })
  it('asks again on every write while the browser keeps no cookie, and never on the server', async () => {
    const transport = vi.fn(async (_path: string, _init: Headers) => ({ state: 'applying' }))
    const bootstrap = vi.fn(async (_path: string) => ({ token: `issued-${bootstrap.mock.calls.length}` }))
    vi.stubGlobal('useRequestFetch', () => transport)
    vi.stubGlobal('$fetch', bootstrap)
    // No `document` at all: the server holds no live cookie.
    const api = useSubscriptionApi()
    await api.resumeSubscription()
    await api.resumeSubscription()
    expect(csrfHeaders(transport)).toEqual(['issued-1', 'issued-2'])
  })
  it('asks for a new token and sends the write once more on 403 csrf_failed', async () => {
    browserCookies('__Host-liwan_csrf=stale')
    const transport = vi.fn(async (_path: string, init: Headers) => {
      if (init.headers?.['x-liwan-csrf'] !== 'issued-1') throw refusal(403, 'csrf_failed')
      return { state: 'applying' }
    })
    const bootstrap = vi.fn(async (_path: string) => ({ token: `issued-${bootstrap.mock.calls.length}` }))
    vi.stubGlobal('useRequestFetch', () => transport)
    vi.stubGlobal('$fetch', bootstrap)
    expect(await useSubscriptionApi().resumeSubscription()).toEqual({ state: 'applying' })
    expect(bootstrap.mock.calls).toEqual([['/api/commercial/csrf']])
    expect(csrfHeaders(transport)).toEqual(['stale', 'issued-1'])
  })
  it('surfaces a second csrf_failed instead of asking again', async () => {
    browserCookies('__Host-liwan_csrf=stale')
    const transport = vi.fn(async (_path: string, _init: Headers): Promise<unknown> => { throw refusal(403, 'csrf_failed') })
    const bootstrap = vi.fn(async (_path: string) => ({ token: 'issued-1' }))
    vi.stubGlobal('useRequestFetch', () => transport)
    vi.stubGlobal('$fetch', bootstrap)
    await expect(useSubscriptionApi().resumeSubscription()).rejects.toEqual(refusal(403, 'csrf_failed'))
    expect(transport).toHaveBeenCalledTimes(2)
    expect(bootstrap).toHaveBeenCalledTimes(1)
  })
  it.each([[403, 'forbidden'], [500, 'csrf_failed'], [400, 'csrf_failed'], [500, 'internal']])('retries no %i answer that carries %s', async (status, code) => {
    browserCookies('__Host-liwan_csrf=live')
    const transport = vi.fn(async (_path: string, _init: Headers): Promise<unknown> => { throw refusal(status, code) })
    const bootstrap = vi.fn(async (_path: string) => ({ token: 'issued-1' }))
    vi.stubGlobal('useRequestFetch', () => transport)
    vi.stubGlobal('$fetch', bootstrap)
    await expect(useSubscriptionApi().resumeSubscription()).rejects.toEqual(refusal(status, code))
    expect(transport).toHaveBeenCalledTimes(1)
    expect(bootstrap).not.toHaveBeenCalled()
  })
  it('changes the branches and orders an AI top-up on the direct routes, each with its own key and the write token', async () => {
    const order = { id: 'order-1' }
    const transport = vi.fn(async (_path: string, _init: Headers & { method?: string; body?: Record<string, unknown> }) => ({ order, replay: false }) as unknown)
    browserCookies('__Host-liwan_csrf=csrf-token')
    vi.stubGlobal('useRequestFetch', () => transport)
    const api = useSubscriptionApi()
    expect(await api.changeBranches('branch-archive:k', { expected_subscription_revision: 4, archive: ['b-1'] })).toEqual({ order, replay: false })
    expect(await api.orderAiTopup('ai-topup:k', { amount_minor: 5000, expected_subscription_revision: 4 })).toEqual({ order, replay: false })
    const [[branchPath, branchInit], [topupPath, topupInit]] = transport.mock.calls as [[string, any], [string, any]]
    expect([branchPath, branchInit.method, branchInit.headers]).toEqual(['/api/commercial/v1/branches', 'POST', { 'x-liwan-csrf': 'csrf-token' }])
    expect(branchInit.body).toEqual({ expected_subscription_revision: 4, archive: ['b-1'], idempotency_key: expect.stringMatching(/^[0-9a-f-]{36}$/) })
    expect([topupPath, topupInit.method]).toEqual(['/api/commercial/v1/ai-topups', 'POST'])
    expect(topupInit.body).toEqual({ amount_minor: 5000, expected_subscription_revision: 4, idempotency_key: expect.stringMatching(/^[0-9a-f-]{36}$/) })
    // No quote, catalog or accept call is left on the client.
    expect(api).not.toHaveProperty('branchQuote'); expect(api).not.toHaveProperty('accept'); expect(api).not.toHaveProperty('catalog')
  })
  it('reads the offered top-up amounts and accepts only the contract answer', async () => {
    const catalog = { currency: 'SAR', exponent: 2, amounts_minor: [5000, 10000], minimum_minor: 5000, usd_rate: '3.75' }
    const transport = vi.fn(async (_path: string, _init?: Headers): Promise<unknown> => catalog)
    vi.stubGlobal('useRequestFetch', () => transport)
    expect(await useSubscriptionApi().aiTopupCatalog()).toEqual(catalog)
    expect(transport.mock.calls[0]![0]).toBe('/api/commercial/v1/ai-topups')
    transport.mockResolvedValueOnce({ ...catalog, price_per_unit: 1 })
    await expect(useSubscriptionApi().aiTopupCatalog()).rejects.toThrow()
  })
  it('reads the agreement and accepts only the customer shape, never a guide price, a floor, a seller or a draft', async () => {
    const agreement = {
      id: '00000000-0000-4000-8000-000000000050', version: 2, status: 'active', issued_at: '2026-10-01T08:00:00.000Z',
      apps: ['pmo', 'hr'], users: 12, storage_mb: 20480, extra_branches: 2, ai_allowance_units: null, trial_days: 0,
      cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 150000, setup_fee_minor: 0, currency: 'SAR', exponent: 2, starts: 'now', flow: CUSTOMER_AGREEMENT_FLOWS.active,
    }
    const answer = { active: agreement, pending: null }
    const transport = vi.fn(async (_path: string, _init?: Headers): Promise<unknown> => answer)
    vi.stubGlobal('useRequestFetch', () => transport)
    expect(await useSubscriptionApi().agreement()).toEqual(answer)
    expect(transport.mock.calls[0]![0]).toBe('/api/commercial/v1/agreement')
    for (const extra of [{ guide_minor: 90000 }, { floor_minor: 80000 }, { seller: { id: 1, display_name: 'Sales' } }, { status: 'draft' }]) {
      transport.mockResolvedValueOnce({ active: { ...agreement, ...extra }, pending: null })
      await expect(useSubscriptionApi().agreement()).rejects.toThrow()
    }
  })
})
