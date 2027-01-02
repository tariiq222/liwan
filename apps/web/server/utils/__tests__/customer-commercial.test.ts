import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { verifyServiceRequest } from '@liwan/commercial-contracts/server'
import { assertCustomerMutationOrigin, assertNoForgedFields, csrfMatches, customerPrincipal, customerCommercialEnabled, customerRoute, allowPaymentReturn, forwardCustomerRequest, forwardHumanCheck, issueCsrfCookie, resetHumanCheckCacheForTests, PAYMENT_RETURN_LIMITS, paymentReturnStoreSize, rateLimitMutation, prospectLanding, relayPaymentReturn, resetRateLimitForTests, signedBodyFor } from '../customer-commercial'
import { deriveCustomerCapabilities } from '../../../app/utils/customerCapabilities'

// These events are bare objects, so the session's admission is answered here; the apiSessionAdmission suites run the real one on this route.
vi.mock('../apiSessionAdmission', () => ({ requireRequestSession: vi.fn(async () => undefined) }))
vi.mock('../tenantRequest', async (orig) => {
  const actual = await orig<typeof import('../tenantRequest')>()
  return { ...actual, tenantRequest: vi.fn(actual.tenantRequest) }
})
import { requireRequestSession } from '../apiSessionAdmission'
import { tenantRequest } from '../tenantRequest'
// Business-contract unit tests use a parsed-body fixture; the wire suite exercises
// incremental budgets, stalled sockets and admission using the real reader.
vi.mock('../tenantTransport', async original => {
  const actual = await original<typeof import('../tenantTransport')>()
  return { ...actual, boundedTenantBody: vi.fn(), withTenantBody: async (_event: unknown, _scope: unknown, run: () => unknown) => run() }
})
import { boundedTenantBody } from '../tenantTransport'

const KEY = 'k'.repeat(48)
const CSRF = 'c'.repeat(40)
const config = { customerCommercialEnabled: true, customerCommercialControlUrl: 'https://control.example', customerCommercialServiceKey: KEY, customerCommercialIssuer: 'customer-web', customerCommercialPublicOrigin: 'https://acme.example', customerCommercialTenantId: 'tenant-acme', odooUrl: 'https://odoo.example' }
const me = (capabilities: string[]) => ({ id: 7, name: 'U', login: 'u', email: '', lang: 'ar_001', tz: 'UTC', role: 'employee', capabilities, home_capabilities: capabilities, company: { id: 1, name: 'C' }, companies: [{ id: 1, name: 'C' }], home_company_id: 1, is_root_company: true })

function setup(opts: { method?: string; url?: string; body?: string; headers?: Record<string, string>; cookies?: Record<string, string>; caps?: string[]; cfg?: Record<string, unknown> } = {}) {
  const headers: Record<string, string> = { cookie: 'session_id=s', origin: 'https://acme.example', 'content-type': 'application/json', 'x-liwan-csrf': CSRF, ...opts.headers }
  const cookies: Record<string, string> = { '__Host-liwan_csrf': CSRF, ...opts.cookies }
  vi.stubGlobal('useRuntimeConfig', () => ({ ...config, ...opts.cfg }))
  vi.stubGlobal('getMethod', () => opts.method ?? 'GET')
  vi.stubGlobal('getHeader', (_e: unknown, n: string) => headers[n])
  vi.stubGlobal('getCookie', (_e: unknown, n: string) => cookies[n])
  vi.stubGlobal('setCookie', vi.fn())
  vi.stubGlobal('getRequestURL', () => new URL(opts.url ?? 'https://acme.example/api/commercial/v1/subscription'))
  vi.mocked(boundedTenantBody).mockResolvedValue(opts.body === undefined ? undefined : Buffer.from(opts.body))
  vi.stubGlobal('setResponseStatus', vi.fn())
  vi.stubGlobal('setResponseHeader', vi.fn())
  vi.stubGlobal('createError', (e: { statusCode: number; data: unknown }) => Object.assign(new Error(), e))
  const raw = vi.fn().mockResolvedValue({ status: 200, _data: { ok: true } })
  vi.stubGlobal('$fetch', Object.assign(vi.fn().mockResolvedValue(me(opts.caps ?? ['settings.subscription.manage'])), { raw }))
  return raw
}
beforeEach(() => resetRateLimitForTests())
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers() })

describe('capability mapping', () => {
  it('subscription managers get the full customer set; settings readers read only; others nothing', () => {
    const derive = (capabilities: string[] | undefined) => deriveCustomerCapabilities({ role: 'employee', capabilities })
    expect(derive(['settings.subscription.manage'])).toEqual(['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read'])
    expect(derive(['settings.branding.manage'])).toEqual([])
    expect(derive(['access.roles.manage'])).toEqual([])
    expect(derive(['access.users.read'])).toEqual(['subscription.read'])
    expect(derive(['pmo.tasks.read', 'hr.employees.manage'])).toEqual([])
    expect(derive(undefined)).toEqual([])
  })
})

describe('customer commercial BFF', () => {
  it.each([
    { method: 'GET', path: 'trial/end-preview', needs: 'subscription.read' },
    { method: 'POST', path: 'trial/retry', needs: 'subscription.manage' },
  ])('forwards $method $path with its server-owned capability', async ({ method, path, needs }) => {
    expect(customerRoute(method, path)).toEqual({ upstream: `/v1/customer/${path}`, needs })
    const raw = setup({ method, url: `https://acme.example/api/commercial/v1/${path}`, body: method === 'POST' ? '{}' : undefined })
    expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
    expect(raw.mock.calls[0]?.[0]).toBe(`https://control.example/v1/customer/${path}`)
  })
  it('keeps trial preview readable but refuses a read-only trial retry before forwarding', async () => {
    const raw = setup({ method: 'POST', url: 'https://acme.example/api/commercial/v1/trial/retry', body: '{}' })
    vi.mocked($fetch).mockResolvedValueOnce({ ...me(['settings.subscription.manage']), read_only: true })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403, data: { code: 'user_read_only' } })
    expect(raw).not.toHaveBeenCalled()
    const reads = setup({ url: 'https://acme.example/api/commercial/v1/trial/end-preview' })
    vi.mocked($fetch).mockResolvedValueOnce({ ...me(['access.users.read']), read_only: true })
    expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
    expect(reads).toHaveBeenCalledOnce()
  })
  it('requires subscription management for trial retry', async () => {
    const raw = setup({ method: 'POST', url: 'https://acme.example/api/commercial/v1/trial/retry', body: '{}', caps: ['access.users.read'] })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403 })
    expect(raw).not.toHaveBeenCalled()
  })
  it.each([undefined, 500, 503])('reports a principal transport failure (%s) as temporary unavailable', async statusCode => {
    setup()
    vi.mocked($fetch).mockRejectedValueOnce(Object.assign(new Error('upstream unavailable'), { statusCode }))
    await expect(customerPrincipal({} as never, config)).rejects.toMatchObject({ statusCode: 503, data: { code: 'commercial_unavailable' } })
  })
  it.each([401, 403])('preserves a real principal authentication refusal (%s)', async statusCode => {
    setup()
    vi.mocked($fetch).mockRejectedValueOnce(Object.assign(new Error('refused'), { statusCode }))
    await expect(customerPrincipal({} as never, config)).rejects.toMatchObject({ statusCode: 401, data: { code: 'unauthorized' } })
  })
  it.each([
    ['demo_expired', 403, 'demo_expired'],
    ['tenant_suspended', 401, 'unauthorized'],
  ])('answers a 403 %s principal refusal with %s %s', async (refusal, statusCode, code) => {
    setup()
    vi.mocked($fetch).mockRejectedValueOnce(Object.assign(new Error('refused'), { statusCode: 403, data: { code: refusal } }))
    await expect(customerPrincipal({} as never, config)).rejects.toMatchObject({ statusCode, data: { code } })
  })
  it('throws a refused admission as it is, before the tenant binding and before /api/v1/me', async () => {
    const raw = setup()
    const refusal = Object.assign(new Error('refused'), { statusCode: 429, data: { code: 'rate_limited' } })
    vi.mocked(requireRequestSession).mockRejectedValueOnce(refusal)
    await expect(customerPrincipal({} as never, { ...config, customerCommercialTenantId: undefined })).rejects.toBe(refusal)
    expect($fetch).not.toHaveBeenCalled()
    expect(raw).not.toHaveBeenCalled()
    await expect(customerPrincipal({} as never, { ...config, customerCommercialTenantId: undefined })).rejects.toMatchObject({ statusCode: 503, data: { code: 'commercial_unavailable' } })
  })
  it('is 404 when disabled and never calls upstream', async () => {
    const raw = setup({ cfg: { customerCommercialEnabled: false } })
    expect(customerCommercialEnabled({ customerCommercialEnabled: 'false' })).toBe(false)
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 404 })
    expect(raw).not.toHaveBeenCalled()
  })
  it('derives the principal server-side and signs it into the request', async () => {
    const raw = setup()
    expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
    const [url, init] = raw.mock.calls[0]!
    expect(url).toBe('https://control.example/v1/customer/subscription')
    const h = init.headers as Record<string, string>
    expect(h).not.toHaveProperty('cookie')
    const principal = JSON.parse(Buffer.from(h['x-liwan-principal']!, 'base64').toString())
    expect(principal).toEqual({ actor_id: '7', kind: 'customer', tenant_id: 'tenant-acme', capabilities: ['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read'] })
    const ok = verifyServiceRequest({ method: 'GET', path: '/v1/customer/subscription', body: signedBodyFor(h['x-liwan-principal']!, undefined), key: KEY, headers: h })
    expect(ok).toMatchObject({ actor: 7, issuer: 'customer-web' })
    // Tampering with the principal invalidates the signature.
    const forged = Buffer.from(JSON.stringify({ ...principal, tenant_id: 'tenant-other' })).toString('base64')
    expect(verifyServiceRequest({ method: 'GET', path: '/v1/customer/subscription', body: signedBodyFor(forged, undefined), key: KEY, headers: h })).toBeNull()
  })
  it.each([
    ['GET', 'subscription', undefined],
    ['GET', 'invoices', undefined],
    ['POST', 'orders/abc/payment-attempts', '{}'],
    ['POST', 'invoices/inv1/bank-transfer-claim', '{}'],
  ] as const)('forwards %s %s for the manager of a tenant suspended for an unpaid invoice', async (method, rest, body) => {
    const raw = setup({ method, url: `https://acme.example/api/commercial/v1/${rest}`, body })
    vi.mocked($fetch).mockResolvedValueOnce({ ...me(['settings.subscription.manage']), platform: { schema_version: 1, policy_revision: 3, is_demo: false, demo_expires_at: null, state: 'payment_suspended', valid_until: null, read_only: true, readable_features: [], writable_features: [] } })
    await forwardCustomerRequest({} as never)
    expect(raw).toHaveBeenCalledOnce()
  })
  it.each([
    ['GET', 'subscription', undefined],
    ['POST', 'quotes', '{}'],
  ] as const)('answers 404 to %s %s inside a demo workspace, before anything reaches the control plane', async (method, rest, body) => {
    const raw = setup({ method, url: `https://acme.example/api/commercial/v1/${rest}`, body })
    vi.mocked($fetch).mockResolvedValueOnce({ ...me(['settings.subscription.manage']), platform: { schema_version: 1, policy_revision: 3, is_demo: true, demo_expires_at: '2026-12-24T10:00:00Z', state: 'active', valid_until: null, read_only: false, readable_features: [], writable_features: [] } })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 404, data: { code: 'not_found' } })
    expect(raw).not.toHaveBeenCalled()
  })
  it.each([
    ['GET', 'subscription', undefined, 404, 'not_found'],
    ['POST', 'quotes', '{}', 403, 'support_cannot_decide'],
  ] as const)('answers vendor support %s %s inside a demo workspace with its own refusal', async (method, rest, body, statusCode, code) => {
    const raw = setup({ method, url: `https://acme.example/api/commercial/v1/${rest}`, body })
    vi.mocked($fetch).mockResolvedValueOnce({ ...me(['settings.subscription.manage']), role: 'vendor', platform: { schema_version: 1, policy_revision: 3, is_demo: true, demo_expires_at: '2026-12-24T10:00:00Z', state: 'active', valid_until: null, read_only: false, readable_features: [], writable_features: [] } })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode, data: { code } })
    expect(raw).not.toHaveBeenCalled()
  })
  it('does not forward commercial writes by a read-only account', async () => {
    const raw = setup({ method: 'POST', url: 'https://acme.example/api/commercial/v1/orders/abc/payment-attempts', body: '{}' })
    vi.mocked($fetch).mockResolvedValueOnce({ ...me(['settings.subscription.manage']), read_only: true })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403, data: { code: 'user_read_only' } })
    expect(raw).not.toHaveBeenCalled()
  })
  it.each([
    { method: 'GET', path: 'subscription' },
    { method: 'POST', path: 'preview', body: '{}' },
  ])('keeps $method $path available to a read-only account', async ({ method, path, body }) => {
    const raw = setup({ method, url: `https://acme.example/api/commercial/v1/${path}`, body })
    vi.mocked($fetch).mockResolvedValueOnce({ ...me(['settings.subscription.manage']), read_only: true })
    expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
    expect(raw).toHaveBeenCalledOnce()
  })
  it('keeps the control-plane refusal code on a 409', async () => {
    const raw = setup({ url: 'https://acme.example/api/commercial/v1/trial/convert', method: 'POST', body: '{"plan_id":"p"}' })
    raw.mockRejectedValueOnce(Object.assign(new Error('refused'), { statusCode: 409, data: { code: 'tenant_upgrade_required', message: 'tenant needs an upgrade' } }))
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 409, data: { code: 'tenant_upgrade_required' } })
  })
  it('rejects forged tenant/customer/capability fields in query and body with 400', async () => {
    const raw = setup({ url: 'https://acme.example/api/commercial/v1/usage?tenant_id=other' })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 400, data: { code: 'forbidden_field' } })
    setup({ method: 'POST', url: 'https://acme.example/api/commercial/v1/quotes', body: JSON.stringify({ kind: 'new', nested: { customer_id: 'x' } }) })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 400 })
    setup({ method: 'POST', url: 'https://acme.example/api/commercial/v1/quotes', body: JSON.stringify({ capabilities: ['subscription.manage'] }) })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 400 })
    expect(raw).not.toHaveBeenCalled()
    expect(() => assertNoForgedFields({ a: [{ Tenant_ID: 1 }] })).toThrow()
  })
  it('requires CSRF header = cookie, JSON, and same origin for mutations', async () => {
    const body = JSON.stringify({ kind: 'new' })
    const url = 'https://acme.example/api/commercial/v1/quotes'
    setup({ method: 'POST', url, body, headers: { 'x-liwan-csrf': 'z'.repeat(40) } })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403, data: { code: 'csrf_failed' } })
    setup({ method: 'POST', url, body, headers: { origin: 'https://evil.example' } })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403, data: { code: 'cross_site_request' } })
    setup({ method: 'POST', url, body, headers: { 'sec-fetch-site': 'cross-site' } })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403 })
    setup({ method: 'POST', url, body, headers: { 'content-type': 'text/plain' } })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 415 })
    const raw = setup({ method: 'POST', url, body })
    await forwardCustomerRequest({} as never)
    expect(raw.mock.calls[0]![1].body).toBe(body)
    expect(csrfMatches(CSRF, CSRF)).toBe(true); expect(csrfMatches('short', 'short')).toBe(false)
  })
  it('enforces capabilities per route before calling upstream', async () => {
    const raw = setup({ method: 'POST', url: 'https://acme.example/api/commercial/v1/orders', body: '{"quote_id":"q"}', caps: ['access.users.read'] })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403 })
    setup({ url: 'https://acme.example/api/commercial/v1/invoices', caps: ['access.users.read'] })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403 })
    setup({ caps: ['pmo.tasks.read'] })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403 })
    expect(raw).not.toHaveBeenCalled()
  })
  it('only forwards the documented customer routes', () => {
    expect(customerRoute('GET', 'subscription')?.upstream).toBe('/v1/customer/subscription')
    expect(customerRoute('POST', 'preview')).toEqual({ upstream: '/v1/customer/preview', needs: 'subscription.read' })
    // A customer never starts a trial: the Liwan team opens it from the vendor side.
    expect(customerRoute('POST', 'trial')).toBeNull()
    expect(customerRoute('POST', 'trial/retry')).toEqual({ upstream: '/v1/customer/trial/retry', needs: 'subscription.manage' })
    expect(customerRoute('GET', 'trial/end-preview')).toEqual({ upstream: '/v1/customer/trial/end-preview', needs: 'subscription.read' })
    expect(customerRoute('POST', 'trial/convert')).toEqual({ upstream: '/v1/customer/trial/convert', needs: 'subscription.manage' })
    expect(customerRoute('POST', 'orders/abc/payment-attempts')?.needs).toBe('subscription.manage')
    expect(customerRoute('POST', 'orders/abc/cancel')?.needs).toBe('subscription.manage')
    expect(customerRoute('GET', 'orders/abc/cancel')).toBeNull()
    expect(customerRoute('GET', 'payment-methods')).toEqual({ upstream: '/v1/customer/payment-methods', needs: 'billing.read' })
    expect(customerRoute('POST', 'payment-methods/abc/remove')).toEqual({ upstream: '/v1/customer/payment-methods/abc/remove', needs: 'subscription.manage' })
    expect(customerRoute('GET', 'payment-methods/abc/remove')).toBeNull()
    expect(customerRoute('POST', 'payment-methods')).toBeNull()
    expect(customerRoute('POST', 'payment-methods/abc')).toBeNull()
    expect(customerRoute('GET', 'orders/abc')).toEqual({ upstream: '/v1/customer/orders/abc', needs: 'subscription.read' })
    expect(customerRoute('POST', 'orders/abc')).toBeNull()
    expect(customerRoute('GET', 'orders/abc/payment-attempts')).toBeNull()
    expect(customerRoute('GET', 'invoices/inv-1')?.needs).toBe('billing.read')
    // A2: a customer's own transfer instructions, under the same capability as the invoice read itself.
    expect(customerRoute('POST', 'invoices/inv-1/bank-transfer-claim')).toEqual({ upstream: '/v1/customer/invoices/inv-1/bank-transfer-claim', needs: 'subscription.manage' })
    expect(customerRoute('GET', 'invoices/inv-1/bank-transfer-claim')).toBeNull()
    expect(customerRoute('GET', 'invoices/inv-1/bank-transfer')).toEqual({ upstream: '/v1/customer/invoices/inv-1/bank-transfer', needs: 'billing.read' })
    expect(customerRoute('POST', 'invoices/inv-1/bank-transfer')).toBeNull()
    expect(customerRoute('GET', 'invoices/inv-1/bank-transfers')).toBeNull()
    // 'invoices/bank-transfer' is indistinguishable from an invoice id named bank-transfer, and answers 404 upstream.
    expect(customerRoute('GET', 'invoices/inv-1/bank-transfer/x')).toBeNull()
    expect(customerRoute('POST', 'branch-quotes')?.needs).toBe('branches.manage')
    expect(customerRoute('GET', '../vendor/plans')).toBeNull()
    expect(customerRoute('GET', 'invoices/a/../b')).toBeNull()
    expect(customerRoute('DELETE', 'subscription')).toBeNull()
    expect(customerRoute('GET', 'admin')).toBeNull()
  })
  describe('write budget of a signed-in user', () => {
    // Every write carries its own session cookie and CSRF token: the budget follows the verified identity, not the cookies.
    const write = async (n: number, who: { id?: number; tenant?: string } = {}) => {
      const token = String(n).padStart(40, 'c')
      setup({
        method: 'POST', url: 'https://acme.example/api/commercial/v1/quotes', body: '{}',
        headers: { cookie: `session_id=s${n}`, 'x-liwan-csrf': token }, cookies: { session_id: `s${n}`, '__Host-liwan_csrf': token },
        cfg: who.tenant ? { customerCommercialTenantId: who.tenant } : {},
      })
      vi.mocked($fetch).mockResolvedValueOnce({ ...me(['settings.subscription.manage']), id: who.id ?? 7 })
      return forwardCustomerRequest({} as never)
    }
    const spend = async () => { for (let n = 0; n < 20; n++) await write(n) }
    it('refuses write 21 inside a minute although every request carries new cookies', async () => {
      await spend()
      await expect(write(20)).rejects.toMatchObject({ statusCode: 429, data: { code: 'rate_limited' } })
    })
    it('leaves another user of the same tenant unaffected', async () => {
      await spend()
      expect(await write(20, { id: 8 })).toEqual({ ok: true })
    })
    it('leaves the same actor id on another tenant unaffected', async () => {
      await spend()
      expect(await write(20, { tenant: 'tenant-other' })).toEqual({ ok: true })
    })
  })
  it('rate-limits mutations per key inside a one-minute window', () => {
    for (let i = 0; i < 20; i++) expect(rateLimitMutation('s', 1000)).toBe(true)
    expect(rateLimitMutation('s', 1001)).toBe(false)
    expect(rateLimitMutation('other', 1001)).toBe(true)
    expect(rateLimitMutation('s', 62_000)).toBe(true)
  })
})

describe('vendor support in the customer BFF', () => {
  // What the support role holds, plus everything a system administrator holds: the role alone decides.
  const SUPPORT_CAPABILITIES = ['settings.branding.manage', 'access.roles.manage', 'access.users.read', 'settings.company.vat.manage', 'settings.subscription.manage']
  const support = { ...me(SUPPORT_CAPABILITIES), role: 'vendor' }
  const asSession = (session: Record<string, unknown>, method: string, path: string, body?: string) => {
    const raw = setup({ method, url: `https://acme.example/api/commercial/v1/${path}`, body })
    vi.mocked($fetch).mockResolvedValueOnce(session)
    return raw
  }
  const principalOf = (raw: ReturnType<typeof setup>) => JSON.parse(Buffer.from((raw.mock.calls[0]![1].headers as Record<string, string>)['x-liwan-principal']!, 'base64').toString())
  const refusal = { statusCode: 403, data: { code: 'support_cannot_decide' } }

  const WRITES = [
    'quotes', 'orders', 'orders/o1/payment-attempts', 'orders/o1/cancel', 'auto-renew', 'subscription/cancel', 'subscription/resume',
    'trial/convert', 'trial/retry', 'payment-methods/pm1/remove', 'invoices/inv1/bank-transfer-claim', 'branch-quotes',
    'deletion/request', 'deletion/confirm', 'deletion/withdraw',
  ]
  it.each(WRITES)('refuses POST %s and sends nothing to the control plane', async (path) => {
    for (const session of [support, { ...support, is_root_company: false }, { ...support, read_only: true }]) {
      const raw = asSession(session, 'POST', path, '{}')
      await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject(refusal)
      expect(raw).not.toHaveBeenCalled()
      expect($fetch).toHaveBeenCalledOnce()
    }
  })
  it.each(WRITES)('still forwards POST %s for the system administrator', async (path) => {
    const raw = asSession({ ...me(SUPPORT_CAPABILITIES), role: 'admin' }, 'POST', path, '{}')
    expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
    expect(raw).toHaveBeenCalledOnce()
    expect(principalOf(raw).capabilities).toEqual(['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read', 'tenant.delete'])
  })
  it.each([
    ['GET', 'subscription'], ['GET', 'catalog'], ['GET', 'trial/end-preview'], ['GET', 'orders/o1'], ['GET', 'invoices'], ['GET', 'invoices/inv1'],
    ['GET', 'invoices/inv1/bank-transfer'], ['GET', 'branches'], ['GET', 'usage'], ['GET', 'payment-methods'], ['GET', 'deletion'], ['POST', 'preview'],
  ])('forwards the read %s %s with a principal that holds the two reads only', async (method, path) => {
    const raw = asSession(support, method, path, method === 'POST' ? '{}' : undefined)
    expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
    expect(raw).toHaveBeenCalledOnce()
    expect(principalOf(raw)).toMatchObject({ actor_id: '7', capabilities: ['subscription.read', 'billing.read'] })
  })
  it('gives a claim from the browser no weight: a field is rejected and a header is ignored', async () => {
    const query = asSession(support, 'GET', 'subscription?capabilities=subscription.manage')
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 400, data: { code: 'forbidden_field' } })
    expect(query).not.toHaveBeenCalled()
    const body = asSession(support, 'POST', 'preview', '{"capabilities":["subscription.manage"]}')
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 400, data: { code: 'forbidden_field' } })
    expect(body).not.toHaveBeenCalled()
    const claimed = asSession(support, 'POST', 'orders', '{"role":"admin","quote_id":"q"}')
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject(refusal)
    expect(claimed).not.toHaveBeenCalled()
    const forged = setup({ headers: { 'x-liwan-principal': Buffer.from(JSON.stringify({ capabilities: ['subscription.manage'] })).toString('base64') } })
    vi.mocked($fetch).mockResolvedValueOnce(support)
    await forwardCustomerRequest({} as never)
    expect(principalOf(forged).capabilities).toEqual(['subscription.read', 'billing.read'])
  })
  it('refuses a customer role that holds settings.branding.manage only and sends nothing upstream', async () => {
    const raw = asSession(me(['settings.branding.manage']), 'POST', 'orders', '{"quote_id":"q"}')
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403, data: { code: 'forbidden' } })
    expect(raw).not.toHaveBeenCalled()
  })
  it('gives subscription.manage to a customer role that holds settings.subscription.manage', async () => {
    const raw = asSession(me(['settings.subscription.manage']), 'POST', 'orders', '{"quote_id":"q"}')
    expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
    expect(principalOf(raw).capabilities).toContain('subscription.manage')
  })
})

describe('mutation origin binding', () => {
  const shared = (host: string) => vi.mocked(tenantRequest).mockReturnValue({ host, tenantId: 't', database: 'd', filestore: 'f', registryRevision: 1 } as never)
  afterEach(() => vi.mocked(tenantRequest).mockReset().mockImplementation(((await_: unknown) => null) as never))
  it('shared: accepts the tenant origin on its own host', () => {
    setup({ headers: { origin: 'https://ta1.example.test' } }); shared('ta1.example.test')
    expect(() => assertCustomerMutationOrigin({} as never, config)).not.toThrow()
  })
  it("shared: rejects A's origin on B's host", () => {
    setup({ headers: { origin: 'https://ta1.example.test' } }); shared('tb2.example.test')
    expect(() => assertCustomerMutationOrigin({} as never, config)).toThrow()
  })
  it('shared: rejects a forged origin, even the configured dedicated one', () => {
    setup({ headers: { origin: 'https://acme.example' } }); shared('ta1.example.test')
    expect(() => assertCustomerMutationOrigin({} as never, config)).toThrow()
  })
  it('dedicated: unchanged, uses the configured origin and 503 when absent', () => {
    setup(); vi.mocked(tenantRequest).mockReturnValue(null)
    expect(() => assertCustomerMutationOrigin({} as never, config)).not.toThrow()
    expect(() => assertCustomerMutationOrigin({} as never, { ...config, customerCommercialPublicOrigin: '' })).toThrow(expect.objectContaining({ statusCode: 503 }))
  })
})

describe('payment return relay', () => {
  const ATTEMPT = '3f2b8c1e-5d4a-4b7e-9c10-2a6d8e0f1b34'
  const ORDER = '9a7c5e3b-1d2f-4a6b-8c0e-4f2a6b8d0c1e'
  const returnSetup = (opts: { method?: string; attempt?: string; query?: string; cfg?: Record<string, unknown> } = {}) => {
    const raw = setup({ method: opts.method ?? 'GET', url: `https://acme.example/api/commercial/payment-callback?attempt=${opts.attempt ?? ATTEMPT}${opts.query ?? ''}`, cookies: {}, headers: { cookie: '' }, cfg: opts.cfg })
    raw.mockResolvedValue({ status: 200, _data: { order_id: ORDER, payment_state: 'paid', fulfillment_state: 'queued' } })
    const status = vi.fn(); const headers: Record<string, string> = {}
    vi.stubGlobal('setResponseStatus', status)
    vi.stubGlobal('setResponseHeader', (_e: unknown, n: string, v: string) => { headers[n] = v })
    return { raw, status, headers }
  }
  it('sends a browser return to the order status after an anonymous signed lookup', async () => {
    const { raw, status, headers } = returnSetup()
    expect(await relayPaymentReturn({} as never)).toBe('')
    expect(status).toHaveBeenLastCalledWith({}, 303)
    expect(headers).toMatchObject({ location: `/subscription/status?order=${ORDER}`, 'cache-control': 'no-store' })
    const [url, init] = raw.mock.calls[0]!
    expect(url).toBe(`https://control.example/v1/customer/payment-returns/${ATTEMPT}`)
    expect(init).toMatchObject({ method: 'POST', redirect: 'error' })
    expect(init.signal).toBeInstanceOf(AbortSignal)
    const h = init.headers as Record<string, string>
    expect(h).not.toHaveProperty('cookie'); expect(h).not.toHaveProperty('x-liwan-principal')
    expect(h['x-liwan-tenant']).toBe('tenant-acme')
    const verify = (key: string, tenant: string) => verifyServiceRequest({ method: 'POST', path: `/v1/customer/payment-returns/${ATTEMPT}`, body: `liwan-payment-return:${tenant}\n`, key, headers: h, anonymous: true })
    expect(verify(KEY, 'tenant-acme')).toMatchObject({ actor: 'anonymous', issuer: 'customer-web' })
    expect(verify(KEY, 'tenant-other')).toBeNull()
    expect(verify('x'.repeat(48), 'tenant-acme')).toBeNull()
  })
  describe('the provider return of a card form payment', () => {
    const SECRET = 's'.repeat(32)
    const PAYMENT = 'pay_8f3a1c2d-aaaa'
    const card = (query: string) => {
      const ctx = returnSetup({ query })
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
      return { ...ctx, warn }
    }
    it('forwards the payment id as a signed hint, never the secret or the provider status, and drops every parameter from the redirect', async () => {
      const { raw, headers, warn } = card(`&k=${SECRET}&id=${PAYMENT}&status=paid&message=x`)
      await relayPaymentReturn({} as never)
      const [url, init] = raw.mock.calls[0]!
      expect(url).toBe(`https://control.example/v1/customer/payment-returns/${ATTEMPT}?payment=${PAYMENT}`)
      expect(JSON.stringify([url, init])).not.toContain(SECRET)
      const h = init.headers as Record<string, string>
      expect(verifyServiceRequest({ method: 'POST', path: `/v1/customer/payment-returns/${ATTEMPT}?payment=${PAYMENT}`, body: 'liwan-payment-return:tenant-acme\n', key: KEY, headers: h, anonymous: true })).toMatchObject({ actor: 'anonymous' })
      // The hint is part of what is signed: another one does not verify.
      expect(verifyServiceRequest({ method: 'POST', path: `/v1/customer/payment-returns/${ATTEMPT}?payment=pay_other_1234`, body: 'liwan-payment-return:tenant-acme\n', key: KEY, headers: h, anonymous: true })).toBeNull()
      expect(headers.location).toBe(`/subscription/status?order=${ORDER}`)
      expect(headers['referrer-policy']).toBe('no-referrer')
      expect(JSON.stringify(warn.mock.calls)).not.toContain(SECRET)
    })
    it.each(['', '&id=', '&id=short', '&id=has%20space%20in%20it', `&id=${'x'.repeat(101)}`, '&id=a/b/c/d/e/f/g/h'])('forwards no hint for the id %j', async query => {
      const { raw } = card(query)
      await relayPaymentReturn({} as never)
      expect(raw.mock.calls[0]![0]).toBe(`https://control.example/v1/customer/payment-returns/${ATTEMPT}`)
    })
    it('never logs the secret when the lookup fails', async () => {
      const { raw, warn } = card(`&k=${SECRET}&id=${PAYMENT}`)
      raw.mockRejectedValue(Object.assign(new Error(`down ${SECRET}`), { statusCode: 503 }))
      const error = vi.spyOn(console, 'error').mockImplementation(() => {})
      await relayPaymentReturn({} as never)
      expect(JSON.stringify([warn.mock.calls, error.mock.calls])).not.toContain(SECRET)
    })
  })
  describe('on the LiwanOS public host', () => {
    const TOKEN = 'p'.repeat(40)
    const saved = { mode: process.env.LIWAN_TENANCY_MODE, token: process.env.LIWAN_SHARED_PROXY_TOKEN }
    beforeEach(() => { process.env.LIWAN_TENANCY_MODE = 'shared'; process.env.LIWAN_SHARED_PROXY_TOKEN = TOKEN })
    afterEach(() => { for (const [name, value] of [['LIWAN_TENANCY_MODE', saved.mode], ['LIWAN_SHARED_PROXY_TOKEN', saved.token]] as const) { if (value === undefined) delete process.env[name]; else process.env[name] = value } })
    const publicReturn = (state = 'paid', attemptStatus?: string) => {
      const ctx = returnSetup({ cfg: { customerCommercialPublicOrigin: 'https://app.liwan.example', customerCommercialTenantId: '' } })
      vi.stubGlobal('getRequestURL', () => new URL(`https://app.liwan.example/api/commercial/payment-callback?attempt=${ATTEMPT}`))
      vi.stubGlobal('getHeader', (_e: unknown, n: string) => ({ host: 'app.liwan.example', 'x-liwan-proxy-token': TOKEN }[n]))
      ctx.raw.mockResolvedValue({ status: 200, _data: { order_id: ORDER, payment_state: state, fulfillment_state: 'not_started', ...(attemptStatus ? { attempt_status: attemptStatus } : {}) } })
      return ctx
    }
    it('signs the lookup for the public tenant, with no tenant host, and lands on the payment-done page', async () => {
      vi.mocked(tenantRequest).mockClear()
      const { raw, status, headers } = publicReturn()
      await relayPaymentReturn({} as never)
      expect(status).toHaveBeenLastCalledWith({}, 303)
      expect(headers.location).toBe('/payment-done?result=paid')
      const h = raw.mock.calls[0]![1].headers as Record<string, string>
      expect(h['x-liwan-tenant']).toBe('public')
      expect(verifyServiceRequest({ method: 'POST', path: `/v1/customer/payment-returns/${ATTEMPT}`, body: 'liwan-payment-return:public\n', key: KEY, headers: h, anonymous: true })).toMatchObject({ actor: 'anonymous' })
      expect(tenantRequest).not.toHaveBeenCalled()
    })
    it.each([
      ['paid', 'succeeded', '/payment-done?result=paid'],
      ['paid', 'canceled', '/payment-done?result=paid'],
      ['not_required', undefined, '/payment-done?result=paid'],
      ['refund_pending', 'succeeded', '/payment-done?result=failed'],
      ['refunded', undefined, '/payment-done?result=failed'],
      ['awaiting_payment', 'failed', '/payment-done?result=failed'],
      ['awaiting_payment', 'canceled', '/payment-done?result=failed'],
      ['awaiting_payment', 'pending', '/payment-done'],
      ['awaiting_payment', 'redirected', '/payment-done'],
      ['awaiting_payment', 'created', '/payment-done'],
      ['awaiting_payment', 'unknown', '/payment-done'],
      ['awaiting_payment', undefined, '/payment-done'],
    ])('lands a %s order (attempt=%s) on %s', async (state, attemptStatus, location) => {
      const { headers } = publicReturn(state, attemptStatus)
      await relayPaymentReturn({} as never)
      expect(headers.location).toBe(location)
    })
    it('classifies prospectLanding directly for paid, refunded, terminal failed/canceled and pending attempts', () => {
      expect(prospectLanding({ orderId: ORDER, paymentState: 'paid', attemptStatus: 'canceled' })).toBe('/payment-done?result=paid')
      expect(prospectLanding({ orderId: ORDER, paymentState: 'not_required' })).toBe('/payment-done?result=paid')
      expect(prospectLanding({ orderId: ORDER, paymentState: 'refund_pending' })).toBe('/payment-done?result=failed')
      expect(prospectLanding({ orderId: ORDER, paymentState: 'refunded' })).toBe('/payment-done?result=failed')
      expect(prospectLanding({ orderId: ORDER, paymentState: 'awaiting_payment', attemptStatus: 'failed' })).toBe('/payment-done?result=failed')
      expect(prospectLanding({ orderId: ORDER, paymentState: 'awaiting_payment', attemptStatus: 'canceled' })).toBe('/payment-done?result=failed')
      expect(prospectLanding({ orderId: ORDER, paymentState: 'awaiting_payment', attemptStatus: 'pending' })).toBe('/payment-done')
      expect(prospectLanding({ orderId: ORDER, paymentState: 'awaiting_payment' })).toBe('/payment-done')
      expect(prospectLanding(null)).toBe('/payment-done')
    })
    it('never claims a payment it could not verify, and answers a provider POST with 204', async () => {
      const failed = publicReturn(); failed.raw.mockRejectedValue(Object.assign(new Error('down'), { statusCode: 503 }))
      await relayPaymentReturn({} as never)
      expect(failed.headers.location).toBe('/payment-done')
      expect(prospectLanding(null)).toBe('/payment-done')
      const post = publicReturn(); vi.stubGlobal('getMethod', () => 'POST')
      await relayPaymentReturn({} as never)
      expect(post.status).toHaveBeenLastCalledWith({}, 204)
    })
    it('treats a wrong proxy token as a tenant request, never a prospect one', async () => {
      const { raw } = publicReturn()
      vi.stubGlobal('getHeader', (_e: unknown, n: string) => ({ host: 'app.liwan.example', 'x-liwan-proxy-token': 'x'.repeat(40) }[n]))
      vi.mocked(tenantRequest).mockImplementationOnce(() => { throw new Error('tenant_boundary_rejected') })
      await relayPaymentReturn({} as never)
      expect(raw).not.toHaveBeenCalled()
    })
  })
  it.each(['not-a-uuid', '', '../x'])('makes no control-plane call for the attempt %j', async attempt => {
    const { raw, headers } = returnSetup({ attempt })
    await relayPaymentReturn({} as never)
    expect(raw).not.toHaveBeenCalled()
    expect(headers.location).toBe('/subscription')
  })
  it('falls back to the subscription page when the control plane fails or answers nonsense', async () => {
    const failed = returnSetup(); failed.raw.mockRejectedValue(Object.assign(new Error('down'), { statusCode: 503 }))
    await relayPaymentReturn({} as never)
    expect(failed.headers.location).toBe('/subscription')
    const odd = returnSetup(); odd.raw.mockResolvedValue({ status: 200, _data: { order_id: '/evil' } })
    await relayPaymentReturn({} as never)
    expect(odd.headers.location).toBe('/subscription')
  })
  it('answers a provider POST with 204 and never reads the body', async () => {
    const { raw, status } = returnSetup({ method: 'POST' })
    const read = vi.fn(); vi.stubGlobal('readRawBody', read)
    expect(await relayPaymentReturn({} as never)).toBe('')
    expect(status).toHaveBeenLastCalledWith({}, 204)
    expect(raw).toHaveBeenCalledTimes(1)
    expect(read).not.toHaveBeenCalled()
  })
  it('is 404 when the commercial feature is disabled, 405 for other methods, and rate-limited per attempt', async () => {
    const off = returnSetup({ cfg: { customerCommercialEnabled: false } })
    await expect(relayPaymentReturn({} as never)).rejects.toMatchObject({ statusCode: 404 })
    expect(off.raw).not.toHaveBeenCalled()
    const put = returnSetup({ method: 'PUT' })
    await relayPaymentReturn({} as never)
    expect(put.status).toHaveBeenLastCalledWith({}, 405)
    const limited = returnSetup()
    for (let i = 0; i < 25; i++) await relayPaymentReturn({} as never)
    expect(limited.raw).toHaveBeenCalledTimes(PAYMENT_RETURN_LIMITS.perAttempt)
  })
  it('uses the verified host binding as the tenant in shared mode', async () => {
    const { raw } = returnSetup()
    vi.mocked(tenantRequest).mockReturnValueOnce({ tenantId: 'registry-tenant', host: 'acme.example' } as never)
    await relayPaymentReturn({} as never)
    expect((raw.mock.calls[0]![1].headers as Record<string, string>)['x-liwan-tenant']).toBe('registry-tenant')
  })
  it('budgets each client address apart on one tenant, so one visitor cannot spend another\'s returns', async () => {
    const attempt = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
    const send = async (address: string, n: number) => {
      const raw = setup({ method: 'GET', url: `https://acme.example/api/commercial/payment-callback?attempt=${attempt(n)}`, cookies: {}, headers: { cookie: '', 'x-liwan-client-ip': address } })
      raw.mockResolvedValue({ status: 200, _data: { order_id: ORDER, payment_state: 'paid' } })
      vi.stubGlobal('setResponseStatus', vi.fn()); vi.stubGlobal('setResponseHeader', vi.fn())
      await relayPaymentReturn({} as never)
      // The address keys this server's own budget only: the control plane call does not carry it.
      for (const [, init] of raw.mock.calls) expect(init.headers).not.toHaveProperty('x-liwan-client-ip')
      return raw.mock.calls.length
    }
    resetRateLimitForTests()
    for (let n = 0; n < PAYMENT_RETURN_LIMITS.perClient; n++) expect(await send('203.0.113.9', n)).toBe(1)
    expect(await send('203.0.113.9', 900)).toBe(0)
    expect(await send('198.51.100.7', 901)).toBe(1)
  })
  it('limits a client that sends a fresh attempt id every time, without touching the signed-in buckets', async () => {
    const { raw } = returnSetup({ attempt: '00000000-0000-4000-8000-000000000000' })
    for (let i = 0; i < 10; i++) rateLimitMutation('signed-in-user') // an unrelated signed-in user
    const ids = Array.from({ length: PAYMENT_RETURN_LIMITS.perClient + 20 }, (_, n) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`)
    for (const id of ids) {
      setup({ method: 'GET', url: `https://acme.example/api/commercial/payment-callback?attempt=${id}`, headers: { cookie: '', 'x-liwan-client-ip': '203.0.113.9' } })
      vi.stubGlobal('$fetch', Object.assign(vi.fn(), { raw }))
      vi.stubGlobal('setResponseStatus', vi.fn()); vi.stubGlobal('setResponseHeader', vi.fn())
      await relayPaymentReturn({} as never)
    }
    expect(raw).toHaveBeenCalledTimes(PAYMENT_RETURN_LIMITS.perClient)
    // The shared mutation store still holds the user with its own count: 10 used, 10 left of 20.
    for (let i = 0; i < 10; i++) expect(rateLimitMutation('signed-in-user')).toBe(true)
    expect(rateLimitMutation('signed-in-user')).toBe(false)
  })
  it('keeps the payment return store bounded, evicts oldest first, and caps the whole route', () => {
    const now = 1_000_000
    for (let i = 0; i < PAYMENT_RETURN_LIMITS.maxKeys * 2; i++) allowPaymentReturn(`t|10.0.${i % 250}.${i}`, `t|${i}`, now + i * 1000)
    expect(paymentReturnStoreSize()).toBeLessThanOrEqual(PAYMENT_RETURN_LIMITS.maxKeys)
    resetRateLimitForTests()
    let allowed = 0
    for (let i = 0; i < PAYMENT_RETURN_LIMITS.global + 50; i++) if (allowPaymentReturn(`t|client${i}`, `t|attempt${i}`, now)) allowed++
    expect(allowed).toBe(PAYMENT_RETURN_LIMITS.global)
    expect(allowPaymentReturn('t|client-late', 't|attempt-late', now + PAYMENT_RETURN_LIMITS.windowMs + 1)).toBe(true)
  })
  it('logs a short reason without the attempt id when the lookup fails', async () => {
    const { raw } = returnSetup(); raw.mockRejectedValue(Object.assign(new Error('x'), { statusCode: 502 }))
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    await relayPaymentReturn({} as never)
    expect(warn).toHaveBeenCalledWith('[payment-return] lookup failed: http 502')
    expect(JSON.stringify(warn.mock.calls)).not.toContain(ATTEMPT)
    warn.mockRestore()
  })
})

describe('issueCsrfCookie', () => {
  it('sets the double-submit cookie on a browser-side GET when none exists and answers the same token', () => {
    setup({ cookies: { '__Host-liwan_csrf': '' } })
    const { token } = issueCsrfCookie({} as never)
    expect(token).toMatch(/^[0-9a-f]{48}$/)
    expect(setCookie).toHaveBeenCalledWith(expect.anything(), '__Host-liwan_csrf', token, { httpOnly: false, sameSite: 'strict', secure: true, path: '/' })
    expect(setResponseHeader).toHaveBeenCalledWith(expect.anything(), 'Cache-Control', 'no-store')
  })
  it('keeps an existing cookie, answering its token, and answers 404 when subscriptions are off', () => {
    setup()
    expect(issueCsrfCookie({} as never)).toEqual({ token: CSRF })
    expect(setCookie).not.toHaveBeenCalled()
    setup({ cfg: { customerCommercialEnabled: false } })
    expect(() => issueCsrfCookie({} as never)).toThrow()
  })
})

describe('human-check relay', () => {
  const PROXY_TOKEN = 'p'.repeat(40)
  const widget = { site_key: 'site-key-fixture', script_url: 'https://widget.example.test/api.js' }
  beforeEach(() => resetHumanCheckCacheForTests())
  afterEach(() => { vi.unstubAllEnvs(); vi.restoreAllMocks() })
  function humanCheck(answer: { status: number; _data: unknown }, over: { headers?: Record<string, string>; cfg?: Record<string, unknown>; url?: string } = {}) {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', PROXY_TOKEN)
    const raw = setup({
      method: 'POST', url: over.url ?? 'https://acme.example/api/commercial/public/human-check', body: '{"email":"a@gmail.com"}',
      headers: { host: 'acme.example', 'x-liwan-proxy-token': PROXY_TOKEN, ...over.headers }, cfg: over.cfg,
    })
    raw.mockResolvedValue({ ...answer, ok: answer.status >= 200 && answer.status < 300 })
    return raw
  }
  it('relays the flat widget settings, signed over an empty body and with nothing the visitor sent', async () => {
    const raw = humanCheck({ status: 200, _data: widget })
    await expect(forwardHumanCheck({} as never)).resolves.toEqual(widget)
    const [url, options] = raw.mock.calls[0]!
    expect(url).toBe('https://control.example/v1/customer/public/human-check')
    expect(options.body).toBe('{}')
    expect(options.headers.cookie).toBeUndefined()
    expect(verifyServiceRequest({ method: 'POST', path: '/v1/customer/public/human-check', body: 'liwan-public-human-check:\n{}', headers: options.headers, key: KEY, anonymous: true })).toMatchObject({ issuer: 'customer-web', actor: 'anonymous' })
  })
  it('asks the control plane once for many visitors, and again after a minute', async () => {
    const raw = humanCheck({ status: 200, _data: widget })
    const answers = await Promise.all(Array.from({ length: 50 }, () => forwardHumanCheck({} as never)))
    expect(answers.every(answer => JSON.stringify(answer) === JSON.stringify(widget))).toBe(true)
    await expect(forwardHumanCheck({} as never)).resolves.toEqual(widget)
    expect(raw).toHaveBeenCalledTimes(1)
    const later = Date.now() + 61_000
    vi.spyOn(Date, 'now').mockReturnValue(later)
    await expect(forwardHumanCheck({} as never)).resolves.toEqual(widget)
    expect(raw).toHaveBeenCalledTimes(2)
  })
  it('never keeps a failure: the next visitor asks again', async () => {
    humanCheck({ status: 503, _data: { code: 'unavailable' } })
    await expect(forwardHumanCheck({} as never)).rejects.toMatchObject({ statusCode: 503 })
    humanCheck({ status: 200, _data: { ...widget, secret_key: 'leak' } })
    await expect(forwardHumanCheck({} as never)).rejects.toMatchObject({ statusCode: 503 })
    const raw = humanCheck({ status: 200, _data: widget })
    await expect(forwardHumanCheck({} as never)).resolves.toEqual(widget)
    expect(raw).toHaveBeenCalledTimes(1)
  })
  it('fails closed on an answer that carries anything else, an unavailable control plane and a dead transport', async () => {
    humanCheck({ status: 200, _data: { ...widget, secret_key: 'leak' } })
    await expect(forwardHumanCheck({} as never)).rejects.toMatchObject({ statusCode: 503, data: { code: 'unavailable' } })
    humanCheck({ status: 200, _data: { site_key: '', script_url: 'not a url' } })
    await expect(forwardHumanCheck({} as never)).rejects.toMatchObject({ statusCode: 503 })
    humanCheck({ status: 503, _data: { code: 'unavailable' } })
    await expect(forwardHumanCheck({} as never)).rejects.toMatchObject({ statusCode: 503, data: { code: 'unavailable' } })
    humanCheck({ status: 500, _data: { code: 'database_exploded' } })
    await expect(forwardHumanCheck({} as never)).rejects.toMatchObject({ statusCode: 503, data: { code: 'unavailable' } })
    humanCheck({ status: 200, _data: widget }).mockRejectedValue(new Error('socket closed'))
    await expect(forwardHumanCheck({} as never)).rejects.toMatchObject({ statusCode: 503, data: { code: 'unavailable' } })
  })
  it('refuses another origin and a missing origin before the control plane is asked', async () => {
    for (const origin of ['https://evil.example', '']) {
      const raw = humanCheck({ status: 200, _data: widget }, { headers: { origin } })
      await expect(forwardHumanCheck({} as never)).rejects.toMatchObject({ statusCode: 403, data: { code: 'forbidden' } })
      expect(raw).not.toHaveBeenCalled()
    }
  })
  it('is not served without the proxy token, off the common host, with a query, with the integration off or without a signing key', async () => {
    const cases: Array<[string, Parameters<typeof humanCheck>[1]]> = [
      ['no proxy token', { headers: { 'x-liwan-proxy-token': '' } }],
      ['a tenant host', { headers: { host: 'tabc.example' } }],
      ['a query string', { url: 'https://acme.example/api/commercial/public/human-check?x=1' }],
      ['another path', { url: 'https://acme.example/api/commercial/public/human-check/x' }],
      ['the integration off', { cfg: { customerCommercialEnabled: false } }],
    ]
    for (const [name, over] of cases) {
      const raw = humanCheck({ status: 200, _data: widget }, over)
      await expect(forwardHumanCheck({} as never), name).rejects.toMatchObject({ statusCode: 404, data: { code: 'not_found' } })
      expect(raw, name).not.toHaveBeenCalled()
    }
    const raw = humanCheck({ status: 200, _data: widget }, { cfg: { customerCommercialServiceKey: 'short' } })
    await expect(forwardHumanCheck({} as never)).rejects.toMatchObject({ statusCode: 503 })
    expect(raw).not.toHaveBeenCalled()
  })
})

describe('root company only: workspace deletion and subscription writes', () => {
  const ADMIN = ['settings.subscription.manage', 'settings.company.vat.manage']
  // A branch session of the same administrator: the capabilities are the tenant's, the workspace is the root company's.
  const branch = (caps: string[]) => ({ ...me(caps), is_root_company: false })

  it.each([
    ['POST', 'deletion/request', '{}'],
    ['POST', 'deletion/confirm', '{"code":"123456","company_name":"C"}'],
    ['POST', 'deletion/withdraw', '{}'],
    ['POST', 'orders/o1/payment-attempts', '{}'],
    ['POST', 'subscription/cancel', '{}'],
    ['POST', 'auto-renew', '{"enabled":false}'],
  ] as const)('refuses a branch session on %s %s before anything reaches the control plane', async (method, rest, body) => {
    const raw = setup({ method, url: `https://acme.example/api/commercial/v1/${rest}`, body })
    vi.mocked($fetch).mockResolvedValueOnce(branch(ADMIN))
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403, data: { code: 'root_company_required' } })
    expect(raw).not.toHaveBeenCalled()
  })

  it('still lets a branch session read its subscription and its deletion countdown', async () => {
    const subscription = setup({ url: 'https://acme.example/api/commercial/v1/subscription' })
    vi.mocked($fetch).mockResolvedValueOnce(branch(ADMIN))
    expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
    expect(subscription).toHaveBeenCalledOnce()
    const deletion = setup({ url: 'https://acme.example/api/commercial/v1/deletion' })
    vi.mocked($fetch).mockResolvedValueOnce(branch(ADMIN))
    expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
    expect(deletion).toHaveBeenCalledOnce()
  })

  it('still lets a branch session quote its own branch changes, which buys nothing', async () => {
    const raw = setup({ method: 'POST', url: 'https://acme.example/api/commercial/v1/branch-quotes', body: '{"add":[]}' })
    vi.mocked($fetch).mockResolvedValueOnce(branch(ADMIN))
    expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
    expect(raw).toHaveBeenCalledOnce()
  })

  it('forwards the same calls for a root company session', async () => {
    for (const [method, rest, body] of [['POST', 'deletion/request', '{}'], ['POST', 'subscription/cancel', '{}']] as const) {
      const raw = setup({ method, url: `https://acme.example/api/commercial/v1/${rest}`, body })
      vi.mocked($fetch).mockResolvedValueOnce({ ...me(ADMIN), is_root_company: true })
      expect(await forwardCustomerRequest({} as never)).toEqual({ ok: true })
      expect(raw).toHaveBeenCalledOnce()
    }
  })

  it('refuses a session whose /me omits the flag, so the contract default fails closed', async () => {
    const raw = setup({ method: 'POST', url: 'https://acme.example/api/commercial/v1/deletion/request', body: '{}' })
    const { is_root_company: _omitted, ...silent } = me(ADMIN)
    vi.mocked($fetch).mockResolvedValueOnce(silent)
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403, data: { code: 'root_company_required' } })
    expect(raw).not.toHaveBeenCalled()
  })

  it('keeps a read-only administrator at 403 before the root company rule', async () => {
    setup({ method: 'POST', url: 'https://acme.example/api/commercial/v1/subscription/cancel', body: '{}' })
    vi.mocked($fetch).mockResolvedValueOnce({ ...me(ADMIN), read_only: true })
    await expect(forwardCustomerRequest({} as never)).rejects.toMatchObject({ statusCode: 403, data: { code: 'user_read_only' } })
  })
})
