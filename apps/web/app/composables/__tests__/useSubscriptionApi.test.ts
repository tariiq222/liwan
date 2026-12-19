import { fetchWithEvent, type H3Event } from 'h3'
import { computed, effectScope, getCurrentScope, nextTick, onScopeDispose, ref, watch } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useSubscriptionApi, useTrialActivationChecked } from '../useSubscription'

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
  it('reads the trial activation through the page request on the server, so the release pin reaches the BFF', async () => {
    const transport = vi.fn(async (_path: string, _init: { headers: Record<string, string> }) => ({ state: 'ready' }))
    const useCookie = vi.fn()
    vi.stubGlobal('useRequestFetch', () => serverRequestFetch(transport))
    vi.stubGlobal('useCookie', useCookie)
    expect(await useSubscriptionApi().trialActivation()).toEqual({ state: 'ready' })
    expect(transport).toHaveBeenCalledTimes(1)
    const [path, init] = transport.mock.calls[0]!
    expect(path).toBe('/api/commercial/v1/trial/activation')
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
    await api.trialActivation()
    expect(useCookie).not.toHaveBeenCalled()
    await api.activateTrial()
    expect(useCookie).not.toHaveBeenCalled()
    expect(transport.mock.calls.map(([path, init]) => [path, init.headers])).toEqual([
      ['/api/commercial/v1/trial/activation', undefined],
      ['/api/commercial/v1/trial/activation', { 'x-liwan-csrf': 'csrf-token' }],
    ])
  })
  it('follows the browser cookie as it appears, changes and is removed, with no cookie ref to update', async () => {
    const transport = vi.fn(async (_path: string, _init: Headers) => ({ state: 'applying' }))
    const bootstrap = vi.fn(async (_path: string) => ({ token: `issued-${bootstrap.mock.calls.length}` }))
    const jar = browserCookies('')
    vi.stubGlobal('useRequestFetch', () => transport)
    vi.stubGlobal('$fetch', bootstrap)
    const api = useSubscriptionApi()
    await api.activateTrial()             // no cookie: asks, uses the answered token
    jar.value = '__Host-liwan_csrf=issued-1'
    await api.activateTrial()             // cookie appeared: used, no new request
    jar.value = '__Host-liwan_csrf=changed'
    await api.activateTrial()             // cookie changed: the new value wins
    jar.value = ''
    await api.activateTrial()             // browser dropped it: asked again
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
    await api.activateTrial()
    await api.activateTrial()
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
    expect(await useSubscriptionApi().activateTrial()).toEqual({ state: 'applying' })
    expect(bootstrap.mock.calls).toEqual([['/api/commercial/csrf']])
    expect(csrfHeaders(transport)).toEqual(['stale', 'issued-1'])
  })
  it('surfaces a second csrf_failed instead of asking again', async () => {
    browserCookies('__Host-liwan_csrf=stale')
    const transport = vi.fn(async (_path: string, _init: Headers): Promise<unknown> => { throw refusal(403, 'csrf_failed') })
    const bootstrap = vi.fn(async (_path: string) => ({ token: 'issued-1' }))
    vi.stubGlobal('useRequestFetch', () => transport)
    vi.stubGlobal('$fetch', bootstrap)
    await expect(useSubscriptionApi().activateTrial()).rejects.toEqual(refusal(403, 'csrf_failed'))
    expect(transport).toHaveBeenCalledTimes(2)
    expect(bootstrap).toHaveBeenCalledTimes(1)
  })
  it.each([[403, 'forbidden'], [500, 'csrf_failed'], [400, 'csrf_failed'], [500, 'internal']])('retries no %i answer that carries %s', async (status, code) => {
    browserCookies('__Host-liwan_csrf=live')
    const transport = vi.fn(async (_path: string, _init: Headers): Promise<unknown> => { throw refusal(status, code) })
    const bootstrap = vi.fn(async (_path: string) => ({ token: 'issued-1' }))
    vi.stubGlobal('useRequestFetch', () => transport)
    vi.stubGlobal('$fetch', bootstrap)
    await expect(useSubscriptionApi().activateTrial()).rejects.toEqual(refusal(status, code))
    expect(transport).toHaveBeenCalledTimes(1)
    expect(bootstrap).not.toHaveBeenCalled()
  })
})

/** `useCookie` as Nuxt answers it in the browser: one ref, and a watcher that writes `document.cookie` created in the
 *  caller's effect scope and paused when that scope is disposed (nuxt/dist/app/composables/cookie.js). Keeping that
 *  rule is the point of these tests: a stand-in that never pauses would hide a cookie bound to a component. */
function scopedUseCookie(jar: { value: string }) {
  return (name: string, options: { default?: () => string | null } = {}) => {
    const cookie = ref<string | null>(options.default?.() ?? null)
    const write = () => { jar.value = `${name}=${cookie.value ?? ''}` }
    const watcher = watch(cookie, write)
    if (getCurrentScope()) onScopeDispose(() => watcher.pause())
    write()
    return cookie
  }
}

describe('useTrialActivationChecked', () => {
  it('creates one cookie owner per app however often the guard asks, and one per request apart', () => {
    const makeCookie = () => ref<string | null>(null)
    const useCookie = vi.fn(makeCookie)
    const appA = {}
    const appB = {}
    let app = appA
    vi.stubGlobal('useCookie', useCookie)
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('effectScope', effectScope)
    vi.stubGlobal('useNuxtApp', () => app)
    const first = useTrialActivationChecked()
    first.value = 5
    expect(useTrialActivationChecked().value).toBe(5)
    useTrialActivationChecked()
    expect(useCookie).toHaveBeenCalledTimes(1)
    app = appB
    expect(useTrialActivationChecked().value).toBeNull()
    expect(useCookie).toHaveBeenCalledTimes(2)
    expect(first.value).toBe(5)
  })
  it('keeps writing the cookie after the scope that asked first stops', async () => {
    const jar = { value: '' }
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('effectScope', effectScope)
    vi.stubGlobal('useCookie', scopedUseCookie(jar))
    vi.stubGlobal('useNuxtApp', () => ({}))
    // The first caller is a page or the user menu: its scope is the one that goes away when it unmounts.
    const page = effectScope()
    const checked = page.run(() => useTrialActivationChecked())!
    checked.value = 5
    await nextTick()
    expect(jar.value).toBe('liwan_trial_activation_checked=5')
    page.stop()
    // Sign-out or the guard settling the check for a later identity: the write must still reach the browser.
    checked.value = null
    await nextTick()
    expect(jar.value).toBe('liwan_trial_activation_checked=')
    checked.value = 7
    await nextTick()
    expect(checked.value).toBe(7)
    expect(jar.value).toBe('liwan_trial_activation_checked=7')
  })
  it('marks the cookie Secure when the page is served over HTTPS', () => {
    const useCookie = vi.fn(() => ref<string | null>(null))
    vi.stubGlobal('location', { protocol: 'https:' })
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('effectScope', effectScope)
    vi.stubGlobal('useCookie', useCookie)
    vi.stubGlobal('useNuxtApp', () => ({}))
    useTrialActivationChecked()
    expect(useCookie).toHaveBeenCalledWith('liwan_trial_activation_checked', expect.objectContaining({ secure: true }))
  })
})
