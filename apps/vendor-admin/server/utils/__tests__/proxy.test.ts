import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import proxy from '../../api/vendor/v1/[...path]'
import { upstreamTimeoutMs } from '../proxy'
import { UPSTREAM_TIMEOUT_MS } from '../control'
import { at, SESSION, cookieHeader, json, send, stubConfig, stubUpstream } from './harness'

const get = (path: string, headers: Record<string, string> = cookieHeader()) => send(proxy, `/api/vendor/v1${path}`, { method: 'GET', headers })
const post = (path: string, sent: Parameters<typeof send>[2] = { body: { a: 1 } }) => send(proxy, `/api/vendor/v1${path}`, { headers: cookieHeader(), ...sent, ...(sent.headers ? { headers: { ...cookieHeader(), ...sent.headers } } : {}) })
const patch = (path: string, sent: Parameters<typeof send>[2] = { body: { a: 1 } }) => send(proxy, `/api/vendor/v1${path}`, { method: 'PATCH', headers: cookieHeader(), ...sent, ...(sent.headers ? { headers: { ...cookieHeader(), ...sent.headers } } : {}) })

describe('vendor API proxy', () => {
  beforeEach(() => stubConfig())
  afterEach(() => vi.unstubAllGlobals())

  it('answers 401 without a session cookie and calls nothing upstream', async () => {
    const calls = stubUpstream(() => json(200))
    expect(await get('/context', {})).toMatchObject({ status: 401, body: { code: 'unauthorized' } })
    expect(calls).toHaveLength(0)
  })

  it('treats a malformed cookie as no session', async () => {
    const calls = stubUpstream(() => json(200))
    expect((await get('/context', cookieHeader('garbage'))).status).toBe(401)
    expect(calls).toHaveLength(0)
  })

  it('forwards a cookie as is and the actor prefix equals the cookie account id', async () => {
    const other = `42.${'B'.repeat(43)}`
    const calls = stubUpstream(() => json(200, { ok: true }))
    expect((await get('/context', cookieHeader(other))).body).toEqual({ ok: true })
    expect(at(calls, 0).headers['x-liwan-session']).toBe(other)
    expect(at(calls, 0).headers['x-liwan-actor']).toBe('42')
  })

  it('passes the body bytes and the query through', async () => {
    const calls = stubUpstream(() => json(201, { id: 1 }))
    const result = await post('/commercial/agreements?x=1', { body: { b: [1, 2] } })
    expect(result).toMatchObject({ status: 201, body: { id: 1 } })
    expect(at(calls, 0).body).toBe('{"b":[1,2]}')
    expect(at(calls, 0).url.search).toBe('?x=1')
    expect(at(calls, 0).headers['content-type']).toBe('application/json')
  })

  it('passes an upstream 403 step_up_required through unchanged', async () => {
    stubUpstream(() => json(403, { code: 'step_up_required' }))
    expect(await post('/commercial/agreements')).toMatchObject({ status: 403, body: { code: 'step_up_required' } })
  })

  it('passes an upstream 403 forbidden through and keeps the session', async () => {
    stubUpstream(() => json(403, { code: 'forbidden' }))
    const result = await post('/commercial/agreements')
    expect(result).toMatchObject({ status: 403, body: { code: 'forbidden' } })
    expect(result.headers.get('set-cookie')).toBeNull()
  })

  it('passes other upstream 4xx through, with a generic code when the body is not JSON', async () => {
    stubUpstream(() => json(409, { code: 'conflict' }))
    expect(await post('/commercial/agreements')).toMatchObject({ status: 409, body: { code: 'conflict' } })
    stubUpstream(() => new Response('<html>', { status: 422 }))
    expect(await post('/commercial/agreements')).toMatchObject({ status: 422, body: { code: 'vendor_request_failed' } })
  })

  it('answers an upstream 204 with no body', async () => {
    stubUpstream(() => json(204))
    expect(await post('/commercial/agreements/1/approve')).toMatchObject({ status: 204, text: '' })
  })

  it('turns an upstream 5xx, a network failure and a redirect into 503 vendor_unavailable', async () => {
    stubUpstream(() => json(500, { detail: 'secret upstream text' }))
    const failed = await post('/commercial/agreements')
    expect(failed).toMatchObject({ status: 503, body: { code: 'vendor_unavailable' } })
    expect(failed.text).not.toContain('secret')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('boom')))
    expect(await get('/context')).toMatchObject({ status: 503, body: { code: 'vendor_unavailable' } })
  })

  it('lets the provider errors of the AI models route through with only their code, and masks every other 5xx', async () => {
    for (const code of ['provider_timeout', 'provider_unreachable', 'provider_rate_limited', 'provider_error', 'provider_invalid_response']) {
      stubUpstream(() => json(502, { code, detail: 'secret upstream text', field: 'x' }))
      const result = await post('/platform/ai-provider/models', { body: { provider: 'oai' } })
      expect(result, code).toMatchObject({ status: 502, body: { code } })
      expect(result.body).toEqual({ code }); expect(result.text).not.toContain('secret')
    }
    stubUpstream(() => json(502, { code: 'provider_timeout' }))
    expect(await post('/commercial/agreements')).toMatchObject({ status: 503, body: { code: 'vendor_unavailable' } })
    expect(await post('/platform/ai-provider/test', { body: { provider: 'oai', model: 'm' } })).toMatchObject({ status: 503, body: { code: 'vendor_unavailable' } })
    stubUpstream(() => json(502, { code: 'service_unavailable' }))
    expect(await post('/platform/ai-provider/models', { body: { provider: 'oai' } })).toMatchObject({ status: 503, body: { code: 'vendor_unavailable' } })
    stubUpstream(() => json(500, { code: 'provider_timeout' }))
    expect(await post('/platform/ai-provider/models', { body: { provider: 'oai' } })).toMatchObject({ status: 503, body: { code: 'vendor_unavailable' } })
    stubUpstream(() => new Response('not json', { status: 502 }))
    expect(await post('/platform/ai-provider/models', { body: { provider: 'oai' } })).toMatchObject({ status: 503, body: { code: 'vendor_unavailable' } })
  })

  it('clears the cookie on an upstream 401', async () => {
    stubUpstream(() => json(401, { code: 'unauthorized' }))
    const result = await get('/context')
    expect(result.status).toBe(401)
    expect(result.headers.get('set-cookie')).toMatch(/liwan_admin=;/)
  })

  it('rejects a body over 64 KiB with 413', async () => {
    const calls = stubUpstream(() => json(200))
    const rawBody = JSON.stringify({ pad: 'x'.repeat(64 * 1024) })
    expect(await post('/commercial/agreements', { rawBody })).toMatchObject({ status: 413, body: { code: 'payload_too_large' } })
    expect(calls).toHaveLength(0)
  })

  it('rejects a body that is not a JSON object with 400', async () => {
    const calls = stubUpstream(() => json(200))
    for (const rawBody of ['[1]', 'null', '"x"', '{bad']) {
      expect(await post('/commercial/agreements', { rawBody }), rawBody).toMatchObject({ status: 400, body: { code: 'invalid_json' } })
    }
    expect(calls).toHaveLength(0)
  })

  it('rejects a cross-site request with 403 cross_site_request', async () => {
    const calls = stubUpstream(() => json(200))
    expect(await post('/commercial/agreements', { body: {}, headers: { 'sec-fetch-site': 'cross-site' } })).toMatchObject({ status: 403, body: { code: 'cross_site_request' } })
    expect(await post('/commercial/agreements', { body: {}, headers: { origin: 'https://evil.example' } })).toMatchObject({ status: 403 })
    expect(calls).toHaveLength(0)
  })

  it('never reaches the sign-in surface or anything outside /v1/', async () => {
    const calls = stubUpstream(() => json(200))
    expect((await get('/admin/auth/logout')).status).toBe(404)
    expect((await send(proxy, '/api/vendor/other', { method: 'GET', headers: cookieHeader() })).status).toBe(404)
    expect((await send(proxy, '/api/vendor/v1/%2e%2e/admin', { method: 'GET', headers: cookieHeader() })).status).toBe(404)
    expect(calls).toHaveLength(0)
  })

  it('answers 404 for traversal and encoded-slash tricks aimed at the sign-in surface', async () => {
    const calls = stubUpstream(() => json(200))
    for (const path of ['/api/vendor/v1/x/../admin/auth/logout', '/api/vendor/v1/admin%2fauth/logout', '/api/vendor/v1/admin%2Fauth/logout', '/api/vendor/v1/%2e%2e/admin/auth/logout', '/api/vendor/v1/tenants/%2e%2e/%2e%2e/admin/auth/logout', '/api/vendor/v1/tenants\\..\\admin', '/api/vendor/v1//admin/auth/logout', '/api/vendor/v1/admin/auth/logout', '/api/vendor/v1/admin/auth/passkey/options']) {
      expect((await send(proxy, path, { method: 'GET', headers: cookieHeader() })).status, path).toBe(404)
    }
    expect(calls).toHaveLength(0)
  })

  it('forwards only the vendor surface the console uses', async () => {
    const calls = stubUpstream(() => json(200, {}))
    const allowed = ['/context', '/overview', '/targets', '/tenants', '/tenants/00000000-0000-4000-8000-000000000001/operations-grant', '/operations', '/catalog', '/audit', '/commercial/customers', '/commercial/customers/c-1', '/commercial/customers/c-1/invitations', '/commercial/customers/c-1/deletion', '/commercial/deletion-requests', '/commercial/attention', '/commercial/clients', '/commercial/orders/ab-1/cancel', '/commercial/orders/ab-1/payment-attempts', '/commercial/invoice-adjustments/a-1/refund', '/commercial/subscriptions/s-1', '/commercial/subscriptions/s-1/usage', '/commercial/subscriptions/s-1/cancel-renewal', '/commercial/subscriptions/s-1/resume-renewal', '/commercial/invoices/i-1', '/commercial/billing-settings', '/commercial/catalog/releases', '/commercial/agreements', '/commercial/guide-prices', '/shared/tenants/00000000-0000-4000-8000-000000000001/provisioning', '/platform/ai-provider', '/platform/ai-provider/presets', '/platform/ai-provider/models', '/platform/ai-provider/test', '/admin/me', '/admin/accounts', '/leads', '/leads/assignees', '/leads/00000000-0000-4000-8000-000000000001']
    for (const path of allowed) expect((await get(path)).status, path).toBe(200)
    expect(calls).toHaveLength(allowed.length)
    const denied = ['/', '/registry/mutations', '/invitations/accept', '/admin', '/admin/accounts/x/roles', '/admin/accounts/12/other', '/admin/secret', '/internal/anything', '/tenantsx', '/contexts', '/commercial', '/commercial/payment-events/moyasar', '/commercial/payment-simulator/a-1/settle', '/commercial/renewals/run', '/commercial/customers/c-1/trial/x', '/commercial/customers/c-1/deletion/request', '/commercial/customers/c-1/deletion/confirm', '/leads/x/y', '/leads/00000000-0000-4000-8000-000000000001/other', '/commercial/customers/c-1/deletion/withdraw/x', '/commercial/deletion-requests/x', '/commercial/attention/x', '/platform', '/platform/ai-provider/other', '/platform/ai-provider/models/x', '/platform/other', '/commercial/clients/c-1', '/commercial/orders/ab-1/other', '/commercial/invoice-adjustments/a-1', '/commercial/trials/s-1', '/commercial/trials/s-1/other', '/commercial/trials', '/commercial/invoice-adjustments/a-1/other', '/commercial/invoice-adjustments', '/commercial/agreements/a-1/other', '/commercial/agreements/a-1/issue/x', '/commercial/guide-prices/x', '/commercial/plans', '/commercial/plans/p-1', '/commercial/bundles', '/commercial/quotes', '/commercial/customer-quotes', '/commercial/policies', '/commercial/customer-terms', '/commercial/orders', '/commercial/customers/c-1/trial', '/commercial/catalog/releases/r-1/default-bundles', '/commercial/subscriptions/s-1/other', '/commercial/catalog', '/customer/orders', '/customer/invoices/i-1', '/invitations/accept']
    for (const path of denied) expect((await get(path)).status, path).toBe(404)
    expect(calls).toHaveLength(allowed.length)
  })

  it('forwards only GET /catalog and refuses catalog mutations and subpaths', async () => {
    const calls = stubUpstream(() => json(200, { items: [], total: 0 }))
    expect((await get('/catalog')).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['GET /v1/catalog'])
    expect((await post('/catalog')).status).toBe(405)
    expect((await post('/catalog/c-1/publish')).status).toBe(404)
    expect((await post('/catalog/c-1/validate')).status).toBe(404)
    expect((await get('/catalog/c-1')).status).toBe(404)
    expect(calls).toHaveLength(1)
  })

  it('forwards the release 1 billing routes and refuses their near misses', async () => {
    // A1: the console's settings page and its "confirm transfer" action need these exact paths, with these methods.
    const calls = stubUpstream(() => json(200, {}))
    expect((await get('/commercial/billing-settings')).status).toBe(200)
    expect((await patch('/commercial/billing-settings')).status).toBe(200)
    expect((await post('/commercial/invoices/00000000-0000-4000-8000-000000000001/bank-transfer')).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual([
      'GET /v1/commercial/billing-settings',
      'PATCH /v1/commercial/billing-settings',
      'POST /v1/commercial/invoices/00000000-0000-4000-8000-000000000001/bank-transfer',
    ])
    // A near miss at either path is not the route: neither a settings subpath nor a second segment on the transfer.
    for (const path of ['/commercial/billing-settings/extra', '/commercial/billing-settings/x/y', '/commercial/billing-settingsx',
      '/commercial/invoices/i-1/bank-transfer/x', '/commercial/invoices/i-1/bank-transfers', '/commercial/invoices/i-1/refund']) {
      expect((await get(path)).status, path).toBe(404)
    }
    expect(calls).toHaveLength(3)
    // The method is part of the grant for these two routes, checked where the path is resolved (before any forwarding).
    const before = calls.length
    expect((await send(proxy, '/api/vendor/v1/commercial/invoices/00000000-0000-4000-8000-000000000001/bank-transfer', { method: 'GET', headers: cookieHeader() })).status).toBe(405)
    expect(calls).toHaveLength(before)
  })

  it('forwards the AI billing settings with GET and PATCH only, and refuses near misses', async () => {
    const calls = stubUpstream(() => json(200, {}))
    expect((await get('/commercial/ai-billing-settings')).status).toBe(200)
    expect((await patch('/commercial/ai-billing-settings')).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['GET /v1/commercial/ai-billing-settings', 'PATCH /v1/commercial/ai-billing-settings'])
    for (const path of ['/commercial/ai-billing-settings/extra', '/commercial/ai-billing-settingsx', '/commercial/ai-billing']) expect((await get(path)).status, path).toBe(404)
    expect(calls).toHaveLength(2)
    expect((await post('/commercial/ai-billing-settings')).status).toBe(405)
    expect(calls).toHaveLength(2)
  })

  it('forwards a lead with GET and PATCH and the list with GET only', async () => {
    const calls = stubUpstream(() => json(200, {}))
    const lead = '/leads/00000000-0000-4000-8000-000000000001'
    expect((await get('/leads?status=new&page=2')).status).toBe(200)
    expect((await get(lead)).status).toBe(200)
    expect((await patch(lead, { body: { revision: 1, status: 'contacted' } })).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['GET /v1/leads', `GET /v1${lead}`, `PATCH /v1${lead}`])
  })

  it('forwards tying a lead to a customer with POST only', async () => {
    const calls = stubUpstream(() => json(201, {}))
    const link = '/leads/00000000-0000-4000-8000-000000000001/customer'
    expect((await post(link, { body: { revision: 1, customer_id: '00000000-0000-4000-8000-000000000002' } })).status).toBe(201)
    expect((await get(link)).status).toBe(405)
    expect((await patch(link)).status).toBe(405)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual([`POST /v1${link}`])
  })

  it('forwards the AI top-up refund with POST only, and refuses near misses', async () => {
    const calls = stubUpstream(() => json(200, {}))
    const topup = '00000000-0000-4000-8000-000000000001'
    expect((await post(`/commercial/ai-topups/${topup}/refund`)).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual([`POST /v1/commercial/ai-topups/${topup}/refund`])
    expect((await get(`/commercial/ai-topups/${topup}/refund`)).status).toBe(405)
    expect((await patch(`/commercial/ai-topups/${topup}/refund`)).status).toBe(405)
    for (const path of [`/commercial/ai-topups/${topup}`, `/commercial/ai-topups/${topup}/refund/extra`, '/commercial/ai-topups/refund']) expect((await post(path)).status, path).toBe(404)
    expect(calls).toHaveLength(1)
  })

  it('binds the method of the two release 1 billing routes', async () => {
    // Exercised through the real handler: the refusals must happen before anything is forwarded upstream.
    const calls = stubUpstream(() => json(200, {}))
    expect((await get('/commercial/billing-settings')).status).toBe(200)
    expect((await patch('/commercial/billing-settings')).status).toBe(200)
    expect((await post('/commercial/invoices/inv-1/bank-transfer')).status).toBe(200)
    const forwarded = calls.length
    // A method the console never uses on that path is refused, and never reaches the control plane.
    expect((await get('/commercial/invoices/inv-1/bank-transfer')).status).toBe(405)
    expect((await patch('/commercial/invoices/inv-1/bank-transfer')).status).toBe(405)
    expect(calls).toHaveLength(forwarded)
  })

  it('forwards the AI provider redelivery as a POST only, and refuses its near misses', async () => {
    const calls = stubUpstream(() => json(200, { outcome: 'written' }))
    expect(await post('/platform/ai-provider/redeliver', { body: { reason: 'File lost' } })).toMatchObject({ status: 200, body: { outcome: 'written' } })
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['POST /v1/platform/ai-provider/redeliver'])
    const forwarded = calls.length
    for (const method of ['GET', 'PATCH']) {
      expect((await send(proxy, '/api/vendor/v1/platform/ai-provider/redeliver', { method, headers: cookieHeader() })).status, method).toBe(405)
    }
    for (const path of ['/platform/ai-provider/redeliver/x', '/platform/ai-provider/redeliverx']) expect((await post(path)).status, path).toBe(404)
    expect(calls).toHaveLength(forwarded)
    expect(upstreamTimeoutMs('/v1/platform/ai-provider/redeliver')).toBe(UPSTREAM_TIMEOUT_MS)
  })

  it('forwards the saved-card actions as a POST only, and refuses their near misses', async () => {
    const calls = stubUpstream(() => json(200, {}))
    expect((await post('/commercial/subscriptions/s-1/payment-methods/pm-1/remove')).status).toBe(200)
    expect((await post('/commercial/subscriptions/s-1/disable-auto-renew')).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual([
      'POST /v1/commercial/subscriptions/s-1/payment-methods/pm-1/remove',
      'POST /v1/commercial/subscriptions/s-1/disable-auto-renew',
    ])
    const forwarded = calls.length
    expect((await get('/commercial/subscriptions/s-1/disable-auto-renew')).status).toBe(405)
    expect((await get('/commercial/subscriptions/s-1/payment-methods/pm-1/remove')).status).toBe(405)
    for (const path of ['/commercial/subscriptions/s-1/payment-methods', '/commercial/subscriptions/s-1/payment-methods/pm-1', '/commercial/subscriptions/s-1/payment-methods/pm-1/remove/x', '/commercial/subscriptions/s-1/disable-auto-renew/x']) {
      expect((await post(path)).status, path).toBe(404)
    }
    expect(calls).toHaveLength(forwarded)
  })

  it('forwards the customer refund request, as a POST only', async () => {
    // A2: the paid-invoice page offers «طلب استرداد». Without this entry the BFF answered its own 404 and a customer who
    // asked for their money back inside the window could never be refunded from the console.
    const calls = stubUpstream(() => json(201, {}))
    expect((await post('/commercial/invoices/inv-1/refund-request')).status).toBe(201)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['POST /v1/commercial/invoices/inv-1/refund-request'])
    const forwarded = calls.length
    // A method the console never uses is refused before anything is forwarded. (A DELETE with no body is refused 400 by
    // the body reader first; PATCH and PUT reach the method check, which is the guard being tested here.)
    for (const method of ['GET', 'PATCH', 'PUT'] as const)
      expect((await send(proxy, '/api/vendor/v1/commercial/invoices/inv-1/refund-request', { method, body: { a: 1 }, headers: cookieHeader() })).status, method).toBe(405)
    // A near miss is not the route.
    for (const path of ['/commercial/invoices/inv-1/refund-requests', '/commercial/invoices/inv-1/refund', '/commercial/invoice-adjustments/inv-1/refund-request'])
      expect((await post(path)).status, path).toBe(404)
    expect(calls).toHaveLength(forwarded)
  })

  it('forwards the three stuck automatic refund actions, as a POST only, and nothing near them', async () => {
    const calls = stubUpstream(() => json(200, {}))
    for (const action of ['check', 'release', 'record']) expect((await post(`/commercial/invoice-adjustments/a-1/automatic-refund/${action}`)).status, action).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['check', 'release', 'record'].map(action => `POST /v1/commercial/invoice-adjustments/a-1/automatic-refund/${action}`))
    const forwarded = calls.length
    for (const method of ['GET', 'PATCH', 'PUT'] as const)
      expect((await send(proxy, '/api/vendor/v1/commercial/invoice-adjustments/a-1/automatic-refund/release', { method, body: { a: 1 }, headers: cookieHeader() })).status, method).toBe(405)
    // The refund endpoint of a payment, a bare path and a near miss are never the route.
    for (const path of ['/commercial/invoice-adjustments/a-1/automatic-refund', '/commercial/invoice-adjustments/a-1/automatic-refund/refund', '/commercial/invoice-adjustments/a-1/automatic-refund/check/x',
      '/commercial/invoice-adjustments/a-1/automatic-refunds/check', '/commercial/invoice-adjustments/a-1/automatic-refund/force'])
      expect((await post(path)).status, path).toBe(404)
    expect(calls).toHaveLength(forwarded)
  })

  it('forwards the void of an unpaid renewal invoice, as a POST only', async () => {
    const calls = stubUpstream(() => json(200, {}))
    expect((await post('/commercial/invoices/inv-1/void')).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['POST /v1/commercial/invoices/inv-1/void'])
    const forwarded = calls.length
    for (const method of ['GET', 'PATCH', 'PUT'] as const)
      expect((await send(proxy, '/api/vendor/v1/commercial/invoices/inv-1/void', { method, body: { a: 1 }, headers: cookieHeader() })).status, method).toBe(405)
    for (const path of ['/commercial/invoices/inv-1/voids', '/commercial/invoices/inv-1/void/x', '/commercial/invoice-adjustments/inv-1/void'])
      expect((await post(path)).status, path).toBe(404)
    expect(calls).toHaveLength(forwarded)
  })

  it('forwards the printable invoice document, as a GET only', async () => {
    const calls = stubUpstream(() => json(200, {}))
    expect((await get('/commercial/invoices/inv-1/document')).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['GET /v1/commercial/invoices/inv-1/document'])
    const forwarded = calls.length
    for (const method of ['POST', 'PATCH', 'PUT'] as const)
      expect((await send(proxy, '/api/vendor/v1/commercial/invoices/inv-1/document', { method, body: { a: 1 }, headers: cookieHeader() })).status, method).toBe(405)
    for (const path of ['/commercial/invoices/inv-1/documents', '/commercial/invoices/inv-1/document/x', '/commercial/invoice-adjustments/inv-1/document'])
      expect((await get(path)).status, path).toBe(404)
    expect(calls).toHaveLength(forwarded)
  })

  it('forwards the audit record of an invoice export, as a POST only', async () => {
    const calls = stubUpstream(() => json(201, {}))
    expect((await post('/commercial/invoices/export', { body: { row_count: 3 } })).status).toBe(201)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['POST /v1/commercial/invoices/export'])
    const forwarded = calls.length
    for (const method of ['GET', 'PATCH', 'PUT'] as const)
      expect((await send(proxy, '/api/vendor/v1/commercial/invoices/export', { method, ...(method === 'GET' ? {} : { body: { row_count: 3 } }), headers: cookieHeader() })).status, method).toBe(405)
    expect((await post('/commercial/invoices/export/x')).status).toBe(404)
    expect(calls).toHaveLength(forwarded)
  })

  it('lets the console read deletion requests and withdraw one, and never ask for or confirm one', async () => {
    // The customer alone asks for and confirms the deletion of its workspace; the console reads the requests and withdraws on the customer's behalf.
    const calls = stubUpstream(() => json(200, {}))
    expect((await get('/commercial/customers/c-1/deletion')).status).toBe(200)
    expect((await get('/commercial/customers/c-1/deletion/run')).status).toBe(200)
    expect((await get('/commercial/deletion-requests')).status).toBe(200)
    expect((await post('/commercial/customers/c-1/deletion/withdraw')).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['GET /v1/commercial/customers/c-1/deletion', 'GET /v1/commercial/customers/c-1/deletion/run', 'GET /v1/commercial/deletion-requests', 'POST /v1/commercial/customers/c-1/deletion/withdraw'])
    const forwarded = calls.length
    // The withdraw route is POST only; the read routes are GET only.
    expect((await get('/commercial/customers/c-1/deletion/withdraw')).status).toBe(405)
    // The run is a read: nothing can be posted to or patched on it.
    for (const send of [post, patch]) expect((await send('/commercial/customers/c-1/deletion/run')).status).toBe(405)
    expect((await post('/commercial/customers/c-1/deletion')).status).toBe(405)
    expect((await post('/commercial/deletion-requests')).status).toBe(405)
    for (const path of ['/commercial/customers/c-1/deletion/request', '/commercial/customers/c-1/deletion/confirm', '/commercial/customers/c-1/deletion/shorten']) {
      expect((await post(path)).status, path).toBe(404)
      expect((await get(path)).status, path).toBe(404)
    }
    expect(calls).toHaveLength(forwarded)
  })

  it('lets the console change the address on record with PATCH only', async () => {
    const calls = stubUpstream(() => json(200, {}))
    expect((await patch('/commercial/customers/c-1/admin-login', { body: { admin_login: 'new@example.test', reason: 'Manager left' } })).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['PATCH /v1/commercial/customers/c-1/admin-login'])
    expect((await get('/commercial/customers/c-1/admin-login')).status).toBe(405)
    expect((await post('/commercial/customers/c-1/admin-login')).status).toBe(405)
    expect((await patch('/commercial/customers/c-1/admin-login/x')).status).toBe(404)
    expect(calls).toHaveLength(1)
  })

  it('forwards the subscription suspend and resume actions the customer page offers', async () => {
    // Without these the console answered its own 404 and a customer could never be suspended from the page.
    const calls = stubUpstream(() => json(200, {}))
    expect((await post('/commercial/subscriptions/s-1/suspend')).status).toBe(200)
    expect((await post('/commercial/subscriptions/s-1/resume')).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual([
      'POST /v1/commercial/subscriptions/s-1/suspend',
      'POST /v1/commercial/subscriptions/s-1/resume',
    ])
    // Still only those two extra actions, and only on a subscription id.
    // `subscriptions/suspend` is a subscription whose id is "suspend", which the id segment already allowed.
    for (const path of ['/commercial/subscriptions/s-1/suspends', '/commercial/subscriptions/s-1/suspend/x', '/commercial/subscriptions/s-1/delete'])
      expect((await get(path)).status, path).toBe(404)
  })

  it('forwards cancelling a subscription now and extending a trial as POST only, and no longer ends a trial', async () => {
    const calls = stubUpstream(() => json(200, {}))
    expect((await post('/commercial/subscriptions/s-1/cancel-now')).status).toBe(200)
    expect((await post('/commercial/trials/s-1/extend')).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual(['POST /v1/commercial/subscriptions/s-1/cancel-now', 'POST /v1/commercial/trials/s-1/extend'])
    for (const path of ['/commercial/subscriptions/s-1/cancel-now', '/commercial/trials/s-1/extend']) expect((await get(path)).status, path).toBe(405)
    // A trial no longer ends by hand: unpaid, it ends read-only by itself.
    expect((await post('/commercial/trials/s-1/end')).status).toBe(404)
    expect(calls).toHaveLength(2)
  })

  it('binds the account actions and the shared job actions to POST', async () => {
    const calls = stubUpstream(() => json(200, {}))
    const T = '00000000-0000-4000-8000-000000000001'
    const J = '00000000-0000-4000-8000-000000000002'
    const actions = ['/admin/accounts/12/roles', '/admin/accounts/12/disable', '/admin/accounts/12/enable', '/admin/accounts/12/reset', `/shared/tenants/${T}/jobs/${J}/recover`, `/shared/tenants/${J}/jobs/${J}/abandon`]
    for (const path of actions) expect((await post(path)).status, path).toBe(200)
    expect(calls).toHaveLength(actions.length)
    for (const path of actions) for (const send of [get, patch]) expect((await send(path)).status, path).toBe(405)
    expect(calls).toHaveLength(actions.length)
    // The other shared tenant routes the console uses keep their methods.
    expect((await get(`/shared/tenants/${T}/provisioning`)).status).toBe(200)
    expect((await post(`/shared/tenants/${T}/restore-publications/a-1`)).status).toBe(200)
  })

  it('binds the shared backup routes: the listing to GET, the restore approval and the job queue to POST', async () => {
    const calls = stubUpstream(() => json(200, {}))
    const T = '00000000-0000-4000-8000-000000000001'
    const J = '00000000-0000-4000-8000-000000000002'
    expect((await get(`/shared/tenants/${T}/backups`)).status).toBe(200)
    for (const path of [`/shared/tenants/${T}/restore-approvals`, `/shared/tenants/${T}/jobs`]) expect((await post(path, { body: { reason: 'Because' } })).status, path).toBe(200)
    expect(calls).toHaveLength(3)
    for (const send of [post, patch]) expect((await send(`/shared/tenants/${T}/backups`)).status).toBe(405)
    for (const path of [`/shared/tenants/${T}/restore-approvals`, `/shared/tenants/${T}/jobs`]) for (const send of [get, patch]) expect((await send(path)).status, path).toBe(405)
    expect(calls).toHaveLength(3)
    // The progress of one job stays a read, and the existing recover and abandon bindings are untouched.
    expect((await get(`/shared/tenants/${T}/jobs/${J}`)).status).toBe(200)
    expect((await get(`/shared/tenants/${T}/jobs/${J}/recover`)).status).toBe(405)
  })

  it('binds shared restore-publications, job status, and storage routes to their allowed methods', async () => {
    const calls = stubUpstream(() => json(200, {}))
    const T = '00000000-0000-4000-8000-000000000001'
    const J = '00000000-0000-4000-8000-000000000002'
    const pub = `/shared/tenants/${T}/restore-publications/a-1`
    const job = `/shared/tenants/${T}/jobs/${J}`
    const storage = `/shared/tenants/${T}/storage`
    expect((await get(pub)).status).toBe(200)
    expect((await post(pub)).status).toBe(200)
    expect((await get(job)).status).toBe(200)
    expect((await get(storage)).status).toBe(200)
    expect((await post(storage)).status).toBe(200)
    expect(calls.map(c => `${c.method} ${c.url.pathname}`)).toEqual([
      `GET /v1${pub}`,
      `POST /v1${pub}`,
      `GET /v1${job}`,
      `GET /v1${storage}`,
      `POST /v1${storage}`,
    ])
    const forwarded = calls.length
    const deleteBody = JSON.stringify({ a: 1 })
    const methodHeaders = (method: string) => ({
      ...cookieHeader(),
      ...(method === 'DELETE' ? { 'content-length': String(Buffer.byteLength(deleteBody)) } : {}),
    })
    for (const path of [pub, storage]) {
      for (const method of ['PATCH', 'DELETE'] as const) {
        expect((await send(proxy, `/api/vendor/v1${path}`, { method, rawBody: deleteBody, headers: methodHeaders(method) })).status, `${method} ${path}`).toBe(405)
      }
    }
    for (const method of ['POST', 'PATCH', 'DELETE'] as const) {
      expect((await send(proxy, `/api/vendor/v1${job}`, { method, rawBody: deleteBody, headers: methodHeaders(method) })).status, `${method} ${job}`).toBe(405)
    }
    expect(calls).toHaveLength(forwarded)
  })

  it('hands a refused shared backup start to the browser as the control plane answered it', async () => {
    const T = '00000000-0000-4000-8000-000000000001'
    stubUpstream(() => json(409, { code: 'shared_reconciliation_required', message: 'Shared onboarding request rejected' }))
    const response = await post(`/shared/tenants/${T}/jobs`, { body: { reason: 'Because', job: { schemaVersion: 1, requestId: T, operation: 'backup' } } })
    expect(response.status).toBe(409)
    expect(response.body).toMatchObject({ code: 'shared_reconciliation_required' })
  })

  it('waits long enough for the AI provider probes (15 s models, two 20 s asks for a test) and keeps 10 s everywhere else', async () => {
    expect(upstreamTimeoutMs('/v1/platform/ai-provider/models')).toBeGreaterThan(15_000)
    expect(upstreamTimeoutMs('/v1/platform/ai-provider/test')).toBeGreaterThan(40_000)
    for (const path of ['/v1/platform/ai-provider', '/v1/platform/ai-provider/presets', '/v1/commercial/agreements', '/v1/platform/ai-provider/models/x']) expect(upstreamTimeoutMs(path), path).toBe(UPSTREAM_TIMEOUT_MS)
    const timeouts: number[] = []
    const spy = vi.spyOn(AbortSignal, 'timeout').mockImplementation((ms: number) => { timeouts.push(ms); return new AbortController().signal })
    try {
      stubUpstream(() => json(200, { ok: true }))
      await post('/platform/ai-provider/models', { body: { provider: 'oai' } })
      await post('/platform/ai-provider/test', { body: { provider: 'oai', model: 'm' } })
      await get('/platform/ai-provider/presets')
      await get('/context')
    } finally { spy.mockRestore() }
    expect(timeouts).toEqual([30_000, 55_000, 10_000, 10_000])
  })

  it('drops every upstream header, including set-cookie', async () => {
    stubUpstream(() => new Response('{"ok":true}', { status: 200, headers: { 'set-cookie': 'evil=1; Path=/', 'x-powered-by': 'upstream', 'content-type': 'application/json' } }))
    const result = await get('/context')
    expect(result.headers.get('set-cookie')).toBeNull()
    expect(result.headers.get('x-powered-by')).toBeNull()
  })

  it('always labels its bodies application/json, including errors and non-object JSON', async () => {
    stubUpstream(() => new Response('"plain"', { status: 200 }))
    const text = await get('/context')
    expect(text.headers.get('content-type')).toMatch(/^application\/json/)
    expect(text.body).toBe('plain')
    expect((await get('/context', {})).headers.get('content-type')).toMatch(/^application\/json/)
    stubUpstream(() => json(500))
    expect((await get('/context')).headers.get('content-type')).toMatch(/^application\/json/)
  })

  it('rejects a method no route uses, and PUT outside the guide prices', async () => {
    expect((await send(proxy, '/api/vendor/v1/commercial/agreements', { method: 'PUT', body: {}, headers: cookieHeader() })).status).toBe(405)
    expect((await send(proxy, '/api/vendor/v1/context', { method: 'PUT', body: {}, headers: cookieHeader() })).status).toBe(405)
    expect((await send(proxy, '/api/vendor/v1/commercial/guide-prices', { method: 'DELETE', rawBody: '{}', headers: { ...cookieHeader(), 'content-length': '2' } })).status).toBe(405)
  })

  it('binds each agreement route and the guide prices to their own methods', async () => {
    const calls = stubUpstream(() => json(200, {}))
    const as = async (method: string, path: string) => (await send(proxy, `/api/vendor/v1${path}`, { method, ...(method === 'GET' ? {} : { body: { a: 1 } }), headers: cookieHeader() })).status
    const routes = { '/commercial/agreements': ['GET', 'POST'], '/commercial/agreements/a-1': ['PATCH'], '/commercial/agreements/a-1/issue': ['POST'], '/commercial/agreements/a-1/withdraw': ['POST'], '/commercial/agreements/a-1/approve': ['POST'], '/commercial/agreements/a-1/return': ['POST'], '/commercial/agreements/a-1/discard': ['POST'], '/commercial/guide-prices': ['GET', 'PUT'] }
    for (const [path, methods] of Object.entries(routes)) for (const method of ['GET', 'POST', 'PATCH', 'PUT']) expect(await as(method, path), `${method} ${path}`).toBe(methods.includes(method) ? 200 : 405)
    expect(calls).toHaveLength(Object.values(routes).flat().length)
  })

  it('answers 503 for every call when the service key is short or the control URL is not secure', async () => {
    const calls = stubUpstream(() => json(200))
    for (const overrides of [{ serviceKey: 'short' }, { serviceKey: '' }, { controlUrl: '' }, { controlUrl: 'http://control.example.com' }, { controlUrl: 'https://u:p@control.example.com' }, { installationId: '' }]) {
      stubConfig(overrides)
      expect(await get('/context'), JSON.stringify(overrides)).toMatchObject({ status: 503, body: { code: 'vendor_unavailable' } })
    }
    expect(calls).toHaveLength(0)
  })

  it('keeps the raw session out of the response', async () => {
    stubUpstream(() => json(200, { ok: true }))
    expect((await get('/context')).text).not.toContain(SESSION)
  })
})
