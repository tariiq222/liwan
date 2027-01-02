import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createError, setResponseHeader, type H3Event } from 'h3'
import * as transport from '~~/server/utils/tenantTransport'
import * as tenancy from '~~/server/utils/tenantRequest'
import { PLATFORM_CENTER_ROUTES } from '../server/utils/platformCenter/routes'
import { resetPlatformWriteLimitForTests } from '../server/utils/platformCenter/rateLimit'
import { ALL_CAPABILITIES, capabilityAnswer, ISSUER, KEY, ME, SESSION_COOKIE, SUBJECT, startCentre, WORKSPACE } from './helpers'

const admission = vi.hoisted(() => vi.fn(async (_event: H3Event) => {}))
vi.mock('~~/server/utils/apiSessionAdmission', () => ({ requireRequestSession: admission }))

let centre: Awaited<ReturnType<typeof startCentre>>
const baseRuntime = { ...{} as object }
let logged: string[] = []

beforeAll(async () => { centre = await startCentre(); Object.assign(baseRuntime, centre.runtime) })
afterAll(async () => { await centre.stop() })
beforeEach(() => {
  admission.mockReset()
  admission.mockResolvedValue(undefined)
  centre.odooSeen.length = 0
  centre.controlSeen.length = 0
  Object.assign(centre.runtime, baseRuntime)
  centre.state.me = { status: 200, body: ME }
  centre.state.capabilities = { status: 200, body: capabilityAnswer() }
  centre.state.control = { status: 200, body: { items: [], total: 0, page: 1, page_size: 25 } }
  resetPlatformWriteLimitForTests()
  logged = []
  vi.spyOn(console, 'error').mockImplementation((...args: unknown[]) => { logged.push(args.map(String).join(' ')) })
  vi.spyOn(console, 'log').mockImplementation((...args: unknown[]) => { logged.push(args.map(String).join(' ')) })
})
afterEach(() => { vi.restoreAllMocks() })

const DEMO = 'demo-0123456789ab'
const withOnly = (...names: string[]) => { centre.state.capabilities = { status: 200, body: capabilityAnswer(names, (centre.state.me.body as typeof ME).id) } }

describe('the route table', () => {
  it('lists the reads, the withdrawal and the two demo actions, and nothing that starts a deletion or restores', () => {
    expect(PLATFORM_CENTER_ROUTES.map(route => `${route.method} ${route.name}`)).toEqual([
      'GET workspaces.list', 'GET workspaces.state', 'GET subscriptions.state', 'GET demos.list', 'GET operations.list', 'GET operations.get', 'GET backups.list', 'GET backups.workspace',
      'GET health.components', 'GET attention.list', 'GET releases.catalog', 'GET releases.hosts', 'GET audit.list', 'GET audit.platform_calls', 'POST workspaces.deletion.withdraw', 'POST demos.extend', 'POST demos.drop',
    ])
    expect(PLATFORM_CENTER_ROUTES.filter(route => route.method === 'POST').map(route => route.name)).toEqual(['workspaces.deletion.withdraw', 'demos.extend', 'demos.drop'])
    for (const route of PLATFORM_CENTER_ROUTES) expect(route.name).not.toMatch(/restore|suspend|resume|request|confirm|start|run|recover|abandon/)
  })

  it('answers 404 for a deletion start, a confirmation, a restore and a suspension, and calls nothing', async () => {
    for (const path of [`/workspaces/${WORKSPACE}/deletion`, `/workspaces/${WORKSPACE}/deletion/request`, `/workspaces/${WORKSPACE}/deletion/confirm`, `/workspaces/${WORKSPACE}/deletion/run`,
      `/workspaces/${WORKSPACE}/restore`, `/workspaces/${WORKSPACE}/suspend`, `/operations/${WORKSPACE}/recover`, '/restore']) {
      expect((await centre.post(path, { reason: 'because of it' })).status, `POST ${path}`).toBe(404)
      expect((await centre.get(path)).status, `GET ${path}`).toBe(404)
    }
    expect((await centre.get('/workspaces/not-a-uuid/state')).status).toBe(404)
    expect(centre.odooSeen).toHaveLength(0)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('only reads a subscription by a canonical, bounded billing id', async () => {
    for (const id of ['0', '01', '-1', '1234567890123456', WORKSPACE]) {
      expect((await centre.get(`/subscriptions/${id}/state`)).status).toBe(404)
    }
    expect((await centre.post('/subscriptions/23/state', {})).status).toBe(404)
    expect(centre.controlSeen).toHaveLength(0)
    const body = {
      subscription_id: 23, revision: 1, status: 'founding', hold: null, source: null, workspace: null,
      entitlement: null, applied: null, usage: null, mapping_available: false, product_lines: [], module_catalog: null,
      releases: [], releases_total: 0, first_applied_at: null,
    }
    centre.state.control = { status: 200, body }
    const response = await centre.get('/subscriptions/23/state')
    expect(response.status).toBe(200)
    expect(response.headers.get('cache-control')).toBe('no-store')
    expect(JSON.parse(response.text)).toEqual(body)
    centre.state.control = { status: 200, body: { ...body, extra: true } }
    expect((await centre.get('/subscriptions/23/state')).status).toBe(503)
  })

  it('refuses a read by POST and the withdrawal by GET', async () => {
    expect((await centre.post('/workspaces', {})).status).toBe(404)
    expect((await centre.get(`/workspaces/${WORKSPACE}/deletion/withdraw`)).status).toBe(404)
    expect(centre.controlSeen).toHaveLength(0)
  })
})

describe('configuration', () => {
  it.each(['platformCenterControlUrl', 'platformServiceIssuer', 'platformServiceKey'] as const)('answers 404 and calls nothing when %s is unset', async (name) => {
    centre.runtime[name] = ''
    const answer = await centre.get('/workspaces')
    expect(answer.status).toBe(404)
    expect(centre.odooSeen).toHaveLength(0)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('answers 404 for a key under 32 bytes and for a control plane over plain http on a public host', async () => {
    centre.runtime.platformServiceKey = 'short'
    expect((await centre.get('/workspaces')).status).toBe(404)
    centre.runtime.platformServiceKey = KEY
    centre.runtime.platformCenterControlUrl = 'http://control.example.test'
    expect((await centre.get('/workspaces')).status).toBe(404)
    expect(centre.controlSeen).toHaveLength(0)
  })
})

describe('the session and the capability gate', () => {
  it('answers 401 without a session cookie and calls nothing', async () => {
    expect((await centre.get('/workspaces', {})).status).toBe(401)
    expect(centre.odooSeen).toHaveLength(0)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('answers 401 when Odoo does not know the session or answers without an id', async () => {
    centre.state.me = { status: 401, body: {} }
    expect((await centre.get('/workspaces')).status).toBe(401)
    centre.state.me = { status: 200, body: { name: 'no id' } }
    expect((await centre.get('/workspaces')).status).toBe(401)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('answers 503 when Odoo is down', async () => {
    centre.state.me = { status: 502, body: {} }
    expect((await centre.get('/workspaces')).status).toBe(503)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it.each([403, 404])('answers 403 when the capabilities route answers %s (feature off or no grant)', async (status) => {
    centre.state.capabilities = { status, body: {} }
    expect((await centre.get('/workspaces')).status).toBe(403)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('answers 403 without the route\'s capability for every route, and makes no control-plane call', async () => {
    for (const route of PLATFORM_CENTER_ROUTES) {
      withOnly(...ALL_CAPABILITIES.filter(name => name !== route.capability))
      const path = route.upstream(route.pattern.exec(sample(route.name))!).replace('/v1/platform', '')
      const answer = route.method === 'GET' ? await centre.get(path) : await centre.post(path, { reason: 'a good reason' })
      expect(answer.status, route.name).toBe(403)
      expect(JSON.parse(answer.text).data.code, route.name).toBe('forbidden')
    }
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('ignores a capability name the platform does not know', async () => {
    withOnly('workspaces.read', 'something.else')
    expect((await centre.get('/workspaces')).status).toBe(200)
    expect((await centre.get('/health')).status).toBe(403)
  })

  it.each([undefined, null, '', 'not-a-subject', 42])('refuses a malformed or missing staff subject %s before any control-plane call', async subject => {
    centre.state.capabilities = { status: 200, body: { ...capabilityAnswer(), actor_subject: subject } }
    expect((await centre.get('/workspaces')).status).toBe(503)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('refuses an identity change between the account and capability reads', async () => {
    centre.state.capabilities = { status: 200, body: capabilityAnswer(ALL_CAPABILITIES, 73) }
    expect((await centre.get('/workspaces')).status).toBe(401)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('reads subject and grant revocation afresh for every request', async () => {
    expect((await centre.get('/workspaces')).status).toBe(200)
    const nextSubject = '55555555-5555-4555-8555-555555555555'
    centre.state.capabilities = { status: 200, body: capabilityAnswer(ALL_CAPABILITIES, ME.id, nextSubject) }
    expect((await centre.get('/workspaces')).status).toBe(200)
    expect(centre.verified(0)?.envelope.actor_subject).toBe(SUBJECT)
    expect(centre.verified(1)?.envelope.actor_subject).toBe(nextSubject)
    withOnly()
    expect((await centre.get('/workspaces')).status).toBe(403)
    expect(centre.controlSeen).toHaveLength(2)
    expect(centre.odooSeen).toHaveLength(6)
  })

  it('reads the session with the visitor\'s own cookie, for this request only', async () => {
    await centre.get('/workspaces')
    expect(centre.odooSeen.map(seen => seen.url)).toEqual(['/api/v1/me', '/api/v1/platform-center/capabilities'])
    for (const seen of centre.odooSeen) expect(seen.headers.cookie).toBe(SESSION_COOKIE)
  })
})

describe('request session admission', () => {
  const path = `/workspaces/${WORKSPACE}/deletion/withdraw`

  it.each([
    [401, 'session_required'], [403, 'tenant_suspended'], [403, 'demo_expired'],
    [429, 'rate_limited'], [503, 'session_admission_busy'],
  ])('keeps admission refusal %s %s before parsing a write body or asking Odoo', async (statusCode, code) => {
    admission.mockImplementationOnce(async event => {
      setResponseHeader(event, 'retry-after', '7')
      throw createError({ statusCode, data: { code, message: 'Session admission refused' } })
    })
    const bodyReader = vi.spyOn(transport, 'boundedTenantBody')
    const answer = await centre.post(path, 'not JSON')
    expect(answer.status).toBe(statusCode)
    expect(JSON.parse(answer.text).data.code).toBe(code)
    expect(answer.headers.get('cache-control')).toBe('no-store')
    expect(answer.headers.get('retry-after')).toBe('7')
    expect(bodyReader).not.toHaveBeenCalled()
    expect(centre.odooSeen).toHaveLength(0)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('refuses a read before asking Odoo and keeps a 404 uncached', async () => {
    admission.mockRejectedValueOnce(createError({ statusCode: 404, data: { code: 'not_found', message: 'Not found' } }))
    const answer = await centre.get('/workspaces')
    expect(answer.status).toBe(404)
    expect(answer.headers.get('cache-control')).toBe('no-store')
    expect(JSON.parse(answer.text).data.code).toBe('not_found')
    expect(centre.odooSeen).toHaveLength(0)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('keeps config, route, same-site, cookie and query refusals ahead of admission', async () => {
    const key = centre.runtime.platformServiceKey
    centre.runtime.platformServiceKey = ''
    expect((await centre.get('/workspaces')).status).toBe(404)
    centre.runtime.platformServiceKey = key
    expect((await centre.get('/unknown')).status).toBe(404)
    expect((await centre.post(path, {}, { 'sec-fetch-site': 'cross-site' })).status).toBe(403)
    expect((await centre.post(path, {}, { cookie: '' })).status).toBe(401)
    expect((await centre.post(`${path}?page=1`, {})).status).toBe(422)
    expect((await centre.get('/workspaces?actor_user_id=1')).status).toBe(400)
    expect(admission).not.toHaveBeenCalled()
  })

  it('admits once while still reading the current identity and application capabilities on every request', async () => {
    expect((await centre.get('/workspaces')).status).toBe(200)
    expect(admission).toHaveBeenCalledTimes(1)
    expect(centre.odooSeen.map(seen => seen.url)).toEqual(['/api/v1/me', '/api/v1/platform-center/capabilities'])
    centre.state.me = { status: 200, body: { ...ME, id: 73 } }
    withOnly('health.read')
    expect((await centre.get('/workspaces')).status).toBe(403)
    expect(admission).toHaveBeenCalledTimes(2)
    expect(centre.controlSeen).toHaveLength(1)
    withOnly('workspaces.read')
    expect((await centre.get('/workspaces')).status).toBe(200)
    expect(centre.verified(1)?.envelope.actor_user_id).toBe(73)
  })

  it('uses the admitted upstream slot and request cancellation for each dedicated Odoo read', async () => {
    const signals: AbortSignal[] = []
    const withSlot = transport.withUpstreamSlot
    const slots = vi.spyOn(transport, 'withUpstreamSlot').mockImplementation((run, event) => withSlot(signal => {
      signals.push(signal)
      return run(signal)
    }, event))
    const upstream = vi.spyOn(globalThis, 'fetch')
    expect((await centre.get('/workspaces', { cookie: SESSION_COOKIE, authorization: 'Bearer forged' })).status).toBe(200)
    expect(slots).toHaveBeenCalledTimes(2)
    const event = admission.mock.calls[0]![0]
    expect(slots.mock.calls.map(call => call[1])).toEqual([event, event])
    const calls = upstream.mock.calls.filter(([url]) => String(url).startsWith(centre.runtime.odooUrl!))
    expect(calls).toHaveLength(2)
    for (const [index, [, options]] of calls.entries()) {
      expect(options?.signal).toBe(signals[index])
      expect(new Headers(options?.headers).get('cookie')).toBe(SESSION_COOKIE)
      expect(new Headers(options?.headers).get('authorization')).toBeNull()
    }
  })

  it('does not bypass a refused dedicated slot with a direct Odoo fetch', async () => {
    vi.spyOn(transport, 'withUpstreamSlot').mockRejectedValueOnce(new Error('upstream queue is full'))
    const answer = await centre.get('/workspaces')
    expect(answer.status).toBe(503)
    expect(JSON.parse(answer.text).data.code).toBe('service_unavailable')
    expect(answer.headers.get('cache-control')).toBe('no-store')
    expect(centre.odooSeen).toHaveLength(0)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it.each(['shared', 'release'] as const)('keeps the admitted %s request binding on both application reads', async mode => {
    vi.spyOn(tenancy, 'tenantRequest').mockReturnValue(mode === 'shared' ? { tenantId: WORKSPACE, database: 'tenant-a', filestore: 'tenant-a', registryRevision: 9, host: 'tenant.example.test' } : null)
    if (mode === 'release') vi.stubEnv('LIWAN_RELEASE_ROUTES_DIR', '/operator/release-routes')
    admission.mockImplementationOnce(async event => { event.context.companyId = 12 })
    const bound = vi.spyOn(transport, 'tenantTransport').mockImplementation(async (event, _url, route) => {
      expect(event.context.companyId).toBe(12)
      return Response.json(route === '/api/v1/me' ? ME : capabilityAnswer())
    })
    const slots = vi.spyOn(transport, 'withUpstreamSlot')
    try {
      expect((await centre.get('/workspaces')).status).toBe(200)
      const event = admission.mock.calls[0]![0]
      expect(bound.mock.calls.map(call => [call[0], call[1], call[2]])).toEqual([
        [event, centre.runtime.odooUrl, '/api/v1/me'],
        [event, centre.runtime.odooUrl, '/api/v1/platform-center/capabilities'],
      ])
      expect(slots).not.toHaveBeenCalled()
      expect(centre.odooSeen).toHaveLength(0)
    } finally { vi.unstubAllEnvs() }
  })
})

function sample(name: string): string {
  const paths: Record<string, string> = {
    'workspaces.list': '/workspaces', 'workspaces.state': `/workspaces/${WORKSPACE}/state`, 'subscriptions.state': '/subscriptions/23/state', 'demos.list': '/demos', 'operations.list': '/operations', 'operations.get': `/operations/${WORKSPACE}`,
    'backups.list': '/backups', 'backups.workspace': `/workspaces/${WORKSPACE}/backups`, 'health.components': '/health', 'attention.list': '/attention', 'releases.catalog': '/releases/catalog', 'releases.hosts': '/releases/hosts',
    'audit.list': '/audit', 'audit.platform_calls': '/audit/platform-calls',
    'workspaces.deletion.withdraw': `/workspaces/${WORKSPACE}/deletion/withdraw`, 'demos.extend': `/demos/${DEMO}/extend`, 'demos.drop': `/demos/${DEMO}/drop`,
  }
  return paths[name]!
}

describe('the signed call', () => {
  it('signs the current Odoo subject and account id with the configured issuer and key', async () => {
    const answer = await centre.get('/workspaces?page=2&q=acme&mode=saas')
    expect(answer.status).toBe(200)
    expect(answer.headers.get('cache-control')).toBe('no-store')
    expect(centre.controlSeen).toHaveLength(1)
    const seen = centre.controlSeen[0]!
    expect(seen.method).toBe('POST')
    expect(seen.url).toBe('/v1/platform/workspaces')
    const verified = centre.verified()
    expect(verified?.issuer).toBe(ISSUER)
    expect(verified?.envelope).toEqual({ actor_user_id: 42, actor_subject: SUBJECT, input: { page: 2, q: 'acme', mode: 'saas' } })
  })

  it('forwards no cookie, authorization or browser header to the control plane', async () => {
    await centre.get('/workspaces', { cookie: SESSION_COOKIE, authorization: 'Bearer browser-token', origin: 'https://x.example', 'x-forwarded-for': '203.0.113.9' })
    const headers = centre.controlSeen[0]!.headers
    expect(headers.cookie).toBeUndefined()
    expect(headers.authorization).toBeUndefined()
    expect(headers.origin).toBeUndefined()
    expect(headers['x-forwarded-for']).toBeUndefined()
    expect(Object.keys(headers).filter(name => name.startsWith('x-liwan-')).sort()).toEqual(['x-liwan-actor', 'x-liwan-issuer', 'x-liwan-nonce', 'x-liwan-signature', 'x-liwan-timestamp'])
    expect(headers['x-liwan-actor']).toBe('42')
  })

  it('maps each route to the control plane\'s path and its query to the route\'s input', async () => {
    const cases: Array<[string, string, unknown]> = [
      ['/workspaces', '/v1/platform/workspaces', { page: 1 }],
      [`/workspaces/${WORKSPACE}/state`, `/v1/platform/workspaces/${WORKSPACE}/state`, {}],
      ['/subscriptions/23/state', '/v1/platform/subscriptions/23/state', {}],
      ['/demos?page=3', '/v1/platform/demos', { page: 3 }],
      [`/operations?workspace_id=${WORKSPACE}&status=failed`, '/v1/platform/operations', { page: 1, workspace_id: WORKSPACE, status: 'failed' }],
      [`/operations/${WORKSPACE}?source=shared`, `/v1/platform/operations/${WORKSPACE}`, { source: 'shared' }],
      ['/backups', '/v1/platform/backups', { page: 1 }],
      [`/workspaces/${WORKSPACE}/backups?page=2`, `/v1/platform/workspaces/${WORKSPACE}/backups`, { page: 2 }],
      ['/health', '/v1/platform/health', {}],
      ['/attention', '/v1/platform/attention', {}],
      ['/releases/catalog', '/v1/platform/releases/catalog', { page: 1 }],
      ['/releases/hosts', '/v1/platform/releases/hosts', { page: 1 }],
      ['/audit?action=plan.created', '/v1/platform/audit', { page: 1, action: 'plan.created' }],
      ['/audit/platform-calls?user_id=7&result=refused', '/v1/platform/audit/platform-calls', { page: 1, actor_user_id: 7, result: 'refused' }],
    ]
    for (const [browser, upstream, input] of cases) {
      centre.controlSeen.length = 0
      // The fake answer is a list, so a route that answers another shape ends in 503; the call that reached the control plane is what is checked.
      await centre.get(browser)
      expect(centre.controlSeen[0]?.url, browser).toBe(upstream)
      const envelope = centre.verified()?.envelope
      expect(envelope?.actor_user_id, browser).toBe(42)
      expect(envelope?.input, browser).toEqual(input)
    }
  })

  it('takes the filter of the call log as user_id: it is a filter, the signed actor stays the session\'s', async () => {
    await centre.get('/audit/platform-calls?user_id=7')
    expect(centre.verified()?.envelope).toEqual({ actor_user_id: 42, actor_subject: SUBJECT, input: { page: 1, actor_user_id: 7 } })
  })
})

describe('input', () => {
  it.each([
    '/subscriptions/23/state?page=1', '/workspaces?page=0', '/workspaces?page=x', '/workspaces?page=1&page=2', '/workspaces?unknown=1', '/workspaces?mode=nope', '/workspaces?q=',
    `/operations/${WORKSPACE}`, `/operations/${WORKSPACE}?source=other`, '/audit?from=2026-12-02&to=2026-12-01', '/audit/platform-calls?user_id=0',
  ])('answers 422 for %s and calls no control plane', async (path) => {
    const answer = await centre.get(path)
    expect(answer.status).toBe(422)
    expect(JSON.parse(answer.text).data.code).toBe('invalid')
    expect(centre.controlSeen).toHaveLength(0)
  })

  it.each(['actor_user_id', 'ACTOR_USER_ID', 'actorUserId', 'actor_id', 'actor_subject', 'actorSubject', 'ACTOR_SUBJECT', 'issuer'])('refuses a client-supplied %s in the query with 400 and calls nothing', async (key) => {
    const answer = await centre.get(`/workspaces?${key}=1`)
    expect(answer.status).toBe(400)
    expect(JSON.parse(answer.text).data.code).toBe('forbidden_field')
    expect(centre.controlSeen).toHaveLength(0)
    expect(centre.odooSeen).toHaveLength(0)
  })

  it('refuses a client-supplied actor_user_id in the withdrawal body, at any depth', async () => {
    for (const body of [{ reason: 'a good reason', actor_user_id: 9 }, { reason: 'a good reason', nested: { actor_user_id: 9 } }, { reason: 'a good reason', list: [{ actorUserId: 9 }] }, { reason: 'a good reason', nested: { actor_subject: SUBJECT } }, { reason: 'a good reason', list: [{ actorSubject: SUBJECT }] }]) {
      expect((await centre.post(`/workspaces/${WORKSPACE}/deletion/withdraw`, body)).status).toBe(400)
    }
    expect(centre.controlSeen).toHaveLength(0)
  })
})

describe('the withdrawal', () => {
  const path = `/workspaces/${WORKSPACE}/deletion/withdraw`
  const deletion = {
    id: '99999999-2222-4333-8444-555555555555', customer_id: '88888888-2222-4333-8444-555555555555', state: 'withdrawn', requested_at: '2026-12-01T10:00:00.000Z', requested_by: 'customer',
    confirmed_at: null, due_at: null, due_marked_at: null, withdrawn_at: '2026-12-02T10:00:00.000Z', withdrawn_by: 'vendor', withdraw_reason: 'asked to stop',
    renewal_outcome: null, renewal_refusal: null, hold_until: null, deleting_at: null, committed_at: null, deleted_at: null, stuck_at: null, stuck_code: null,
  }

  it('signs {actor_user_id, input: {reason}} and answers the request as it stands', async () => {
    centre.state.control = { status: 200, body: { deletion } }
    const answer = await centre.post(path, { reason: '  asked to stop  ' })
    expect(answer.status).toBe(200)
    expect(JSON.parse(answer.text)).toEqual({ deletion })
    expect(answer.headers.get('cache-control')).toBe('no-store')
    expect(centre.controlSeen[0]!.url).toBe(`/v1/platform${path}`)
    expect(centre.verified()?.envelope).toEqual({ actor_user_id: 42, actor_subject: SUBJECT, input: { reason: 'asked to stop' } })
  })

  it('needs a JSON body from the same site', async () => {
    expect((await centre.post(path, 'reason=x', { 'content-type': 'text/plain' })).status).toBe(415)
    expect((await centre.post(path, { reason: 'a good reason' }, { 'sec-fetch-site': 'cross-site' })).status).toBe(403)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('answers 400 for a body that is not a JSON object and 422 for a bad reason or any other field', async () => {
    expect((await centre.post(path, 'not json')).status).toBe(400)
    expect((await centre.post(path, '[]')).status).toBe(400)
    expect((await centre.post(path, { reason: 'no' })).status).toBe(422)
    expect((await centre.post(path, { reason: 'a good reason', customer_id: WORKSPACE })).status).toBe(422)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('needs the session and the withdraw capability', async () => {
    expect((await centre.post(path, { reason: 'a good reason' }, { cookie: '' })).status).toBe(401)
    withOnly('workspaces.read')
    expect((await centre.post(path, { reason: 'a good reason' })).status).toBe(403)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('refuses any query string, an identity key with 400 as a read does, and calls nothing', async () => {
    for (const query of ['?x=1', '?page=1', '?&']) {
      const answer = await centre.post(`${path}${query}`, { reason: 'a good reason' })
      expect(answer.status, query).toBe(422)
      expect(JSON.parse(answer.text).data.code, query).toBe('invalid')
    }
    const forged = await centre.post(`${path}?actor_user_id=9`, { reason: 'a good reason' })
    expect(forged.status).toBe(400)
    expect(JSON.parse(forged.text).data.code).toBe('forbidden_field')
    expect(centre.odooSeen).toHaveLength(0)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it('limits one user to ten writes a minute', async () => {
    centre.state.control = { status: 200, body: { deletion: null } }
    for (let i = 0; i < 10; i++) expect((await centre.post(path, { reason: 'a good reason' })).status).toBe(200)
    const limited = await centre.post(path, { reason: 'a good reason' })
    expect(limited.status).toBe(429)
    expect(centre.controlSeen).toHaveLength(10)
  })
})

describe('a write by a read-only tenant or account', () => {
  const path = `/workspaces/${WORKSPACE}/deletion/withdraw`
  const writable = { read_only: false }

  it.each([
    ['a read-only account', { read_only: true, platform: writable }, 'user_read_only'],
    ['no account flag', { platform: writable }, 'user_read_only'],
    ['a non-boolean account flag', { read_only: 'false', platform: writable }, 'user_read_only'],
    ['a read-only tenant', { read_only: false, platform: { read_only: true } }, 'tenant_read_only'],
    ['no platform block', { read_only: false }, 'tenant_read_only'],
    ['no tenant flag', { read_only: false, platform: {} }, 'tenant_read_only'],
    ['a non-boolean tenant flag', { read_only: false, platform: { read_only: 0 } }, 'tenant_read_only'],
  ])('refuses the write for %s with 403 and calls no control plane, while reads go on', async (_, flags, code) => {
    centre.state.me = { status: 200, body: { id: 42, ...flags } }
    const answer = await centre.post(path, { reason: 'a good reason' })
    expect(answer.status).toBe(403)
    expect(JSON.parse(answer.text).data.code).toBe(code)
    expect(centre.controlSeen).toHaveLength(0)
    expect((await centre.get('/workspaces')).status).toBe(200)
  })
})

describe('the control plane\'s answer', () => {
  it('turns a 401 into 503 and never shows the key, the issuer or the signature', async () => {
    centre.state.control = { status: 401, body: { code: 'unauthorized', message: `key ${KEY} issuer ${ISSUER}` } }
    const answer = await centre.get('/workspaces')
    expect(answer.status).toBe(503)
    for (const text of [answer.text, ...logged, JSON.stringify([...answer.headers])]) {
      expect(text).not.toContain(KEY)
      expect(text).not.toContain(ISSUER)
    }
    expect(logged.join('\n')).toContain('refused the service signature')
  })

  it('turns a 5xx, an unreachable control plane and an answer that breaks the contract into 503', async () => {
    centre.state.control = { status: 500, body: { code: 'boom' } }
    expect((await centre.get('/workspaces')).status).toBe(503)
    centre.state.control = { status: 200, body: { items: [], total: 0, page: 1, page_size: 25, leaked: 'extra' } }
    expect((await centre.get('/workspaces')).status).toBe(503)
    centre.state.control = { status: 200, body: { items: [{ id: 'not-a-workspace' }], total: 1, page: 1, page_size: 25 } }
    expect((await centre.get('/workspaces')).status).toBe(503)
    centre.runtime.platformCenterControlUrl = 'http://127.0.0.1:1'
    expect((await centre.get('/workspaces')).status).toBe(503)
  })

  it('keeps a refusal\'s status and code but not its words', async () => {
    centre.state.control = { status: 404, body: { code: 'not_found', message: 'secret detail about workspace x' } }
    const answer = await centre.get(`/workspaces/${WORKSPACE}/state`)
    expect(answer.status).toBe(404)
    expect(answer.text).not.toContain('secret detail')
    expect(JSON.parse(answer.text).data).toEqual({ code: 'not_found', message: 'not_found' })
  })

  it('sends every answer uncached, errors included', async () => {
    expect((await centre.get('/workspaces', {})).headers.get('cache-control')).toBe('no-store')
    const unknown = await centre.get('/nope')
    expect(unknown.headers.get('cache-control')).toBe('no-store')
    expect(JSON.parse(unknown.text)).toEqual({ statusCode: 404, data: { code: 'not_found', message: 'Not found' } })
    centre.state.control = { status: 404, body: { code: 'not_found' } }
    expect((await centre.get(`/workspaces/${WORKSPACE}/state`)).headers.get('cache-control')).toBe('no-store')
  })
})

describe('demo actions', () => {
  const EXPIRY = '2026-12-29T10:00:00.000Z'
  const bodies = {
    extend: { hours: 3, expected_expires_at: EXPIRY, reason: 'More time requested' },
    drop: { confirm_slug: DEMO, clear_cooldown: false, reason: 'Visitor has finished' },
  }
  const done = (outcome: string) => ({ status: 200, body: { slug: DEMO, outcome, expires_at: EXPIRY } })

  it.each([['extend', 'extended'], ['drop', 'dropped']] as const)('signs %s with the session actor for the control plane\'s own path', async (action, outcome) => {
    centre.state.control = done(outcome)
    const answer = await centre.post(`/demos/${DEMO}/${action}`, bodies[action])
    expect(answer.status).toBe(200)
    expect(answer.headers.get('cache-control')).toBe('no-store')
    expect(centre.controlSeen[0]!.url).toBe(`/v1/platform/demos/${DEMO}/${action}`)
    expect(centre.controlSeen[0]!.headers.cookie).toBeUndefined()
    expect(centre.verified()!.envelope).toEqual({ actor_user_id: ME.id, actor_subject: SUBJECT, input: bodies[action] })
  })

  it('needs operations.manage and no other write capability', async () => {
    withOnly('workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw')
    expect((await centre.post(`/demos/${DEMO}/drop`, bodies.drop)).status).toBe(403)
    withOnly('operations.manage')
    centre.state.control = done('dropped')
    expect((await centre.post(`/demos/${DEMO}/drop`, bodies.drop)).status).toBe(200)
    expect(centre.controlSeen).toHaveLength(1)
  })

  it('refuses a read-only account, a cross-site request, a forged actor and a malformed slug before the control plane', async () => {
    centre.state.me = { status: 200, body: { ...ME, read_only: true } }
    expect((await centre.post(`/demos/${DEMO}/drop`, bodies.drop)).status).toBe(403)
    centre.state.me = { status: 200, body: ME }
    expect((await centre.post(`/demos/${DEMO}/drop`, bodies.drop, { 'sec-fetch-site': 'cross-site' })).status).toBe(403)
    expect((await centre.post(`/demos/${DEMO}/drop`, { ...bodies.drop, actor_subject: SUBJECT })).status).toBe(400)
    expect((await centre.post('/demos/demo-ABC/drop', bodies.drop)).status).toBe(404)
    expect((await centre.get(`/demos/${DEMO}/drop`)).status).toBe(404)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it.each([
    ['extend', { hours: 25, expected_expires_at: EXPIRY, reason: 'More time requested' }],
    ['extend', { hours: 1, reason: 'More time requested' }],
    ['extend', { hours: 1, expected_expires_at: EXPIRY, reason: 'no' }],
    ['drop', { clear_cooldown: false, reason: 'Visitor has finished' }],
  ])('refuses an invalid %s body %j', async (action, body) => {
    expect((await centre.post(`/demos/${DEMO}/${action}`, body)).status).toBe(422)
    expect(centre.controlSeen).toHaveLength(0)
  })

  it.each(['demo_expiry_changed', 'demo_not_active'])('passes the %s refusal of a stale row to the browser', async code => {
    centre.state.control = { status: 409, body: { code, message: 'internal words' } }
    const answer = await centre.post(`/demos/${DEMO}/extend`, bodies.extend)
    expect(answer.status).toBe(409)
    expect(JSON.parse(answer.text).data).toEqual({ code, message: code })
    expect(answer.text).not.toContain('internal words')
  })
})
