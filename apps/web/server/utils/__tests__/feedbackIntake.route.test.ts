import { execFileSync } from 'node:child_process'
import http from 'node:http'
import https from 'node:https'
import net from 'node:net'
import { mkdtempSync, readFileSync, rmSync, statSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import tls from 'node:tls'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, createError, defineEventHandler, getHeader, setResponseHeader, setResponseStatus, toNodeListener } from 'h3'
import { POOL_LIMITS } from '../bufferAdmission.mjs'
import { resetFeedbackKeysForTests, resetFeedbackRateForTests } from '../feedback-intake'

// Shared mode is the host binding of the request; these two stand in for the registry and the tenant transport.
const shared = vi.hoisted(() => ({ tenantId: null as string | null, me: null as unknown }))
vi.mock('../tenantRequest', () => ({ tenantRequest: () => (shared.tenantId ? { tenantId: shared.tenantId } : null), tenantUpstreamHeaders: () => ({}) }))
vi.mock('../tenantTransport', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../tenantTransport')>()),
  tenantTransport: async () => new Response(JSON.stringify(shared.me), { status: 200, headers: { 'content-type': 'application/json' } }),
}))

const KEY_A = 'key-of-tenant-a-0123456789abcdef'
const KEY_B = 'key-of-tenant-b-0123456789abcdef'
const SECRET_REASON = 'upstream-secret-reason'
const ANSWER = { ticket_number: 'HD-0042', follow_up_url: 'https://support.example.test/my/tickets/HD-0042', next_step: 'We will reply soon.' }
const ME = {
  id: 7, name: 'Sara Ahmad', login: 'sara@acme.test', email: 'sara@acme.test', lang: 'ar_001', tz: 'Asia/Riyadh', role: 'employee',
  company: { id: 1, name: 'Acme' }, companies: [{ id: 1, name: 'Acme' }], home_company_id: 1, home_capabilities: [],
}
const GOOD = { type: 'feedback', subject: 'Slow list', body: 'The list takes long to open.', page: '/crm/leads' }

let intake: http.Server
let odoo: http.Server
/** How often Odoo was asked about a session: by the admission check and by the routes' own read. */
let odooCalls = 0
let app: http.Server
let base: string
let dir: string
let keysFile: string
let config: Record<string, unknown>
let intakeReply: { status: number; body: unknown }
let intakeCalls: { headers: http.IncomingHttpHeaders; body: Record<string, unknown> }[] = []
let intakeFetch: { redirect?: RequestRedirect; signal?: AbortSignal | null } | null = null
let simulateTimeout = false
/** Set to an array to make the intake hold its answers; each entry sends one. */
let held: (() => void)[] | null = null
let sessions: Record<string, { status: number; me?: unknown; code?: string }>
let logs: string[] = []
const realFetch = globalThis.fetch

const writeKeys = (keys: unknown) => writeFileSync(keysFile, typeof keys === 'string' ? keys : JSON.stringify(keys))

beforeAll(async () => {
  for (const [name, value] of Object.entries({ createError, defineEventHandler, getHeader, setResponseHeader, setResponseStatus })) vi.stubGlobal(name, value)
  vi.stubGlobal('useRuntimeConfig', () => config)
  odoo = http.createServer((req, res) => {
    odooCalls++
    const session = Object.entries(sessions).find(([cookie]) => req.headers.cookie?.includes(cookie))?.[1] ?? { status: 401 }
    res.writeHead(session.status, { 'content-type': 'application/json' })
    res.end(JSON.stringify(session.status === 200 ? session.me : { code: session.code }))
  })
  await new Promise<void>(resolve => odoo.listen(0, '127.0.0.1', resolve))
  vi.stubGlobal('$fetch', async (url: string, options: RequestInit) => {
    const response = await realFetch(url, options)
    const data = await response.json()
    if (!response.ok) throw Object.assign(new Error('upstream'), { statusCode: response.status, data })
    return data
  })
  // The intake call is the one fetch the route makes; the test's own client calls pass through.
  vi.stubGlobal('fetch', async (input: string | URL, init?: RequestInit) => {
    if (!String(input).startsWith(`http://127.0.0.1:${(intake.address() as { port: number }).port}/api/v1/integration/`)) return realFetch(input, init)
    intakeFetch = { redirect: init?.redirect, signal: init?.signal }
    if (simulateTimeout) throw Object.assign(new Error('timed out'), { name: 'TimeoutError' })
    return realFetch(input, init)
  })
  intake = http.createServer(async (req, res) => {
    const chunks: Buffer[] = []
    for await (const chunk of req) chunks.push(Buffer.from(chunk))
    intakeCalls.push({ headers: req.headers, body: JSON.parse(Buffer.concat(chunks).toString() || '{}') })
    const answer = () => {
      res.writeHead(intakeReply.status, { 'content-type': 'application/json', 'set-cookie': 'upstream=1', 'x-upstream-secret': SECRET_REASON })
      res.end(JSON.stringify(intakeReply.body))
    }
    if (held) held.push(answer)
    else answer()
  })
  await new Promise<void>(resolve => intake.listen(0, '127.0.0.1', resolve))
  const h3 = createApp()
  h3.use('/config', (await import('../../api/feedback/config.get')).default)
  h3.use('/send', (await import('../../api/feedback/index.post')).default)
  app = http.createServer(toNodeListener(h3))
  await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve))
  base = `http://127.0.0.1:${(app.address() as { port: number }).port}`
  dir = mkdtempSync(join(tmpdir(), 'feedback-keys-'))
  keysFile = join(dir, 'keys.json')
})
afterAll(async () => {
  await Promise.all([intake, odoo, app].map(s => new Promise<void>(resolve => s.close(() => resolve()))))
  vi.unstubAllGlobals()
  rmSync(dir, { recursive: true, force: true })
})
beforeEach(() => {
  resetFeedbackRateForTests()
  resetFeedbackKeysForTests()
  shared.tenantId = null
  writeKeys({ 'tenant-a': KEY_A, 'tenant-b': KEY_B, default: 'key-of-default-0123456789abcdef' })
  config = {
    feedbackIntakeUrl: `http://127.0.0.1:${(intake.address() as { port: number }).port}`,
    feedbackIntakeKeysFile: keysFile,
    customerCommercialTenantId: 'tenant-a',
    odooUrl: `http://127.0.0.1:${(odoo.address() as { port: number }).port}`,
  }
  intakeReply = { status: 201, body: ANSWER }
  intakeCalls = []
  odooCalls = 0
  intakeFetch = null
  simulateTimeout = false
  held = null
  sessions = { 'session_id=sara': { status: 200, me: ME }, 'session_id=other': { status: 200, me: { ...ME, id: 8 } }, 'session_id=readonly': { status: 200, me: { ...ME, id: 9, read_only: true } } }
  logs = []
  for (const level of ['log', 'info', 'warn', 'error'] as const) vi.spyOn(console, level).mockImplementation((...args: unknown[]) => { logs.push(args.map(String).join(' ')) })
})
afterEach(() => { vi.restoreAllMocks() })

type PostOptions = { cookie?: string | null; headers?: Record<string, string>; body?: unknown; raw?: string }
async function post({ cookie = 'session_id=sara', headers = {}, body = GOOD, raw }: PostOptions = {}) {
  const res = await fetch(`${base}/send`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'sec-fetch-site': 'same-origin', ...(cookie ? { cookie } : {}), ...headers },
    body: raw ?? JSON.stringify(body),
  })
  return { status: res.status, body: await res.json().catch(() => null) as { data?: Record<string, unknown> } & Record<string, unknown>, headers: res.headers }
}
async function getConfig(cookie: string | null = 'session_id=sara') {
  const res = await fetch(`${base}/config`, { headers: cookie ? { cookie } : {} })
  return { status: res.status, body: await res.json() as Record<string, unknown>, headers: res.headers }
}
const NO_SESSION = { code: 'session_required', message: 'A valid session is required.' }
const noLeak = (value: unknown) => {
  const text = JSON.stringify(value) + logs.join('\n')
  for (const secret of [KEY_A, KEY_B, SECRET_REASON, 'Bearer', config.feedbackIntakeKeysFile as string]) expect(text).not.toContain(secret)
}

describe('feedback config', () => {
  it('offers no vendor intake and sends nothing for a trusted demo profile', async () => {
    sessions['session_id=sara'] = { status: 200, me: { ...ME, platform: { schema_version: 1, policy_revision: 1, is_demo: true, demo_expires_at: '2026-12-30T10:00:00Z', state: 'active', valid_until: null, read_only: false, readable_features: [], writable_features: [] } } }
    expect((await getConfig()).body).toEqual({ configured: false })
    expect((await post()).status).toBe(404)
    expect(intakeCalls).toEqual([])
  })

  it('needs a session, and says nothing of the intake without one', async () => {
    for (const change of [{}, { feedbackIntakeUrl: '' }, { customerCommercialTenantId: 'tenant-without-key' }]) {
      config = { ...config, ...change }
      for (const cookie of [null, 'liwan-locale=ar', 'session_id=not valid']) {
        const { status, body } = await getConfig(cookie)
        expect(status).toBe(401)
        expect(body.data).toEqual(NO_SESSION)
      }
    }
    expect(odooCalls).toBe(0)
  })

  it('answers configured, uncached, and never the key or the address', async () => {
    const { status, body, headers } = await getConfig()
    expect(status).toBe(200)
    expect(body).toEqual({ configured: true })
    expect(headers.get('cache-control')).toBe('no-store')
    expect(JSON.stringify(body)).not.toMatch(/key|127\.0\.0\.1/i)
  })

  it('answers not configured without an intake address, an address that is not https, or this tenant\'s key', async () => {
    for (const change of [{ feedbackIntakeUrl: '' }, { feedbackIntakeUrl: 'http://intake.example.test' }, { feedbackIntakeUrl: 'https://user:pw@intake.example.test' }, { feedbackIntakeKeysFile: '' }, { customerCommercialTenantId: 'tenant-without-key' }]) {
      config = { ...config, ...change }
      expect((await getConfig()).body).toEqual({ configured: false })
    }
  })

  it('answers not configured for a missing, unreadable or malformed keys file and an entry that is no usable key', async () => {
    config.feedbackIntakeKeysFile = join(dir, 'missing.json')
    expect((await getConfig()).body).toEqual({ configured: false })
    config.feedbackIntakeKeysFile = dir
    expect((await getConfig()).body).toEqual({ configured: false })
    config.feedbackIntakeKeysFile = keysFile
    for (const content of ['not json', '[]', '"key"', JSON.stringify({ 'tenant-a': '' }), JSON.stringify({ 'tenant-a': 5 }), JSON.stringify({ 'tenant-a': 'two words' }), JSON.stringify({ 'tenant-a': 'line\nbreak' })]) {
      writeKeys(content)
      expect((await getConfig()).body).toEqual({ configured: false })
    }
  })

  it('warns once per reason about a configured keys file it cannot use, naming neither path nor content', async () => {
    const warnings = () => logs.filter(line => line.includes('keys file unusable'))
    config.feedbackIntakeKeysFile = join(dir, 'missing.json')
    await getConfig()
    await getConfig()
    expect(warnings()).toEqual(['[feedback] keys file unusable: ENOENT'])
    config.feedbackIntakeKeysFile = keysFile
    writeKeys('{ malformed')
    await getConfig()
    await getConfig()
    writeKeys('[]')
    await getConfig()
    writeKeys({ 'tenant-a': 'two words' })
    await getConfig()
    expect(warnings().slice(1)).toEqual(['[feedback] keys file unusable: invalid_json', '[feedback] keys file unusable: invalid_shape'])
    writeKeys({ 'tenant-a': KEY_A })
    expect((await getConfig()).body).toEqual({ configured: true })
    writeKeys('{ malformed')
    await getConfig()
    expect(warnings()).toHaveLength(4)
    expect(logs.join('\n')).not.toMatch(/malformed|two words|keys\.json|missing\.json/)
  })

  it('reads again a file replaced with the same size and modification time', async () => {
    writeKeys({ 'tenant-x': KEY_A })
    const { atime, mtime } = statSync(keysFile)
    expect((await getConfig()).body).toEqual({ configured: false })
    writeKeys({ 'tenant-a': KEY_A })
    utimesSync(keysFile, atime, mtime)
    expect((await getConfig()).body).toEqual({ configured: true })
  })

  it('reads a keys file the operator replaced', async () => {
    writeKeys({ 'tenant-b': KEY_B })
    expect((await getConfig()).body).toEqual({ configured: false })
    writeKeys({ 'tenant-a': KEY_A, 'tenant-b': KEY_B })
    expect((await getConfig()).body).toEqual({ configured: true })
  })

  it('answers not configured on a customer-hosted install (non_saas)', async () => {
    sessions['session_id=sara'] = { status: 200, me: { ...ME, commercial: { schema_version: 1, mode: 'non_saas', self_service_available: false } } }
    expect((await getConfig()).body).toEqual({ configured: false })
    sessions['session_id=sara'] = { status: 200, me: { ...ME, commercial: { schema_version: 1, mode: 'saas', self_service_available: false } } }
    expect((await getConfig()).body).toEqual({ configured: true })
  })

  it('answers 401 for a cookie the session no longer honours', async () => {
    expect((await getConfig('session_id=expired')).status).toBe(401)
  })
})

describe('feedback send', () => {
  it('sends the five fields with the user taken from the session, and the key of the server\'s own tenant', async () => {
    const { status, body } = await post({ body: { ...GOOD, application: 'crm' } })
    expect(status).toBe(201)
    expect(body).toEqual(ANSWER)
    expect(intakeCalls).toHaveLength(1)
    const { headers, body: sent } = intakeCalls[0]!
    expect(sent).toEqual({ ...GOOD, application: 'crm', user: { name: 'Sara Ahmad', email: 'sara@acme.test', login: 'sara@acme.test' } })
    expect(headers.authorization).toBe(`Bearer ${KEY_A}`)
    expect(headers['content-type']).toBe('application/json')
    expect(headers.cookie).toBeUndefined()
  })

  it('drops every field the browser adds, identity and tenant included', async () => {
    const tampered = { ...GOOD, tenant_id: 'tenant-b', customer_id: 'c-1', capabilities: ['x'], user: { name: 'Mallory', email: 'x', login: 'root' }, actor_id: '1', key: KEY_B }
    expect((await post({ body: tampered })).status).toBe(201)
    expect(Object.keys(intakeCalls[0]!.body).sort()).toEqual(['body', 'page', 'subject', 'type', 'user'])
    expect(intakeCalls[0]!.body.user).toEqual({ name: 'Sara Ahmad', email: 'sara@acme.test', login: 'sara@acme.test' })
  })

  it('uses the key of the user\'s own tenant even when the body and headers name another', async () => {
    const naming = { ...GOOD, tenant_id: 'tenant-b' }
    await post({ body: naming, headers: { 'x-liwan-tenant': 'tenant-b', 'x-tenant-id': 'tenant-b' } })
    expect(intakeCalls[0]!.headers.authorization).toBe(`Bearer ${KEY_A}`)
  })

  it('takes the tenant from the host binding in shared mode', async () => {
    shared.tenantId = 'tenant-b'
    shared.me = ME
    expect((await post({ body: { ...GOOD, tenant_id: 'tenant-a' } })).status).toBe(201)
    expect(intakeCalls[0]!.headers.authorization).toBe(`Bearer ${KEY_B}`)
  })

  it('uses the key named default on a dedicated install without a tenant id', async () => {
    config.customerCommercialTenantId = ''
    await post()
    expect(intakeCalls[0]!.headers.authorization).toBe('Bearer key-of-default-0123456789abcdef')
  })

  it('lets a read-only user send feedback', async () => {
    expect((await post({ cookie: 'session_id=readonly' })).status).toBe(201)
  })

  it('answers 401 without a cookie or with a session that is not valid, configured or not, and sends nothing', async () => {
    for (const change of [{}, { feedbackIntakeUrl: '' }]) {
      config = { ...config, ...change }
      for (const cookie of [null, 'session_id=expired']) {
        const { status, body } = await post({ cookie })
        expect(status).toBe(401)
        expect(body.data).toEqual(NO_SESSION)
      }
    }
    expect(intakeCalls).toHaveLength(0)
  })

  it('answers 403 demo_expired for an expired demo session, and sends nothing', async () => {
    sessions['session_id=ended'] = { status: 403, code: 'demo_expired' }
    const { status, body } = await post({ cookie: 'session_id=ended' })
    expect(status).toBe(403)
    expect(body.data).toEqual({ code: 'demo_expired', message: 'This demo workspace has expired.' })
    expect(intakeCalls).toHaveLength(0)
  })

  it.each([
    [401, 'unauthorized', 401, 'unauthorized'], [403, 'demo_expired', 403, 'demo_expired'], [500, 'server_error', 503, 'unavailable'],
  ])('reads the user again for a verified session, so an end of it (%s %s) answers %s %s at once', async (upstreamStatus, upstreamCode, expected, code) => {
    const cookie = `session_id=ending-${upstreamStatus}`
    sessions[cookie] = { status: 200, me: ME }
    expect((await post({ cookie })).status).toBe(201)
    sessions[cookie] = { status: upstreamStatus, code: upstreamCode }
    const { status, body } = await post({ cookie })
    expect(status).toBe(expected)
    expect(body.data).toEqual({ code })
    expect(intakeCalls).toHaveLength(1)
  })

  it('answers 404 not_found, sending nothing, when this tenant is not configured', async () => {
    for (const change of [{ feedbackIntakeUrl: '' }, { customerCommercialTenantId: 'tenant-without-key' }, { feedbackIntakeKeysFile: join(dir, 'missing.json') }]) {
      config = { ...config, ...change }
      const { status, body } = await post()
      expect(status).toBe(404)
      expect(body.data).toEqual({ code: 'not_found' })
    }
    writeKeys('{ malformed')
    config.feedbackIntakeKeysFile = keysFile
    config.customerCommercialTenantId = 'tenant-a'
    expect((await post()).status).toBe(404)
    expect(intakeCalls).toHaveLength(0)
  })

  it('answers 404 on a customer-hosted install (non_saas)', async () => {
    sessions['session_id=sara'] = { status: 200, me: { ...ME, commercial: { schema_version: 1, mode: 'non_saas', self_service_available: false } } }
    expect((await post()).status).toBe(404)
    expect(intakeCalls).toHaveLength(0)
  })

  it('refuses a cross-site or non-JSON write', async () => {
    expect((await post({ headers: { 'sec-fetch-site': 'cross-site' } })).status).toBe(403)
    expect((await post({ headers: { 'content-type': 'text/plain' } })).status).toBe(415)
    expect(intakeCalls).toHaveLength(0)
  })

  it('answers 422 invalid with the field for a body the schema refuses, sending nothing', async () => {
    const cases: [Record<string, unknown>, string][] = [
      [{ ...GOOD, type: 'complaint' }, 'type'],
      [{ ...GOOD, subject: '' }, 'subject'],
      [{ ...GOOD, body: 'x'.repeat(5001) }, 'body'],
      [{ ...GOOD, page: 'crm/leads' }, 'page'],
      [{ ...GOOD, application: 'x'.repeat(65) }, 'application'],
      [{ ...GOOD, subject: 5 }, 'subject'],
      [{ type: 'feedback' }, 'subject'],
    ]
    for (const [body, field] of cases) {
      const { status, body: answer } = await post({ body })
      expect(status).toBe(422)
      expect(answer.data).toEqual({ code: 'invalid', field })
    }
    expect(intakeCalls).toHaveLength(0)
  })

  it('answers 400 for a body that is not a JSON object and 413 past 48 KiB', async () => {
    for (const raw of ['not json', '[1]', 'null']) expect((await post({ raw })).status).toBe(400)
    expect((await post({ body: { ...GOOD, body: 'x'.repeat(49 * 1024) } })).status).toBe(413)
    expect(intakeCalls).toHaveLength(0)
  })

  it('accepts the longest texts the contract allows, in any script', async () => {
    expect((await post({ body: { ...GOOD, body: '漢'.repeat(5000) } })).status).toBe(201)
    expect((await post({ body: { ...GOOD, subject: '𠀀'.repeat(200), body: '𠀀'.repeat(5000), page: `/${'𠀀'.repeat(2047)}` } })).status).toBe(201)
  })

  it('sends only the path of the page, without query or fragment', async () => {
    for (const page of ['/crm/leads?token=secret', '/crm/leads#private', `/crm/leads#a?b=${'x'.repeat(3000)}`]) {
      expect((await post({ body: { ...GOOD, page } })).status).toBe(201)
    }
    expect(intakeCalls.map(call => call.body.page)).toEqual(['/crm/leads', '/crm/leads', '/crm/leads'])
  })

  const ADMIN = { ...ME, capabilities: ['access.roles.manage'], is_root_company: true }
  it.each([
    ['a plain employee', ME, { feedback: 201, issue: 201, app_trial: 201, subscription_change: 403, subscription_cancel: 403 }],
    ['an administrator of a branch', { ...ADMIN, is_root_company: false }, { feedback: 201, issue: 201, app_trial: 201, subscription_change: 403, subscription_cancel: 403 }],
    ['a read-only administrator', { ...ADMIN, read_only: true }, { feedback: 201, issue: 201, app_trial: 403, subscription_change: 403, subscription_cancel: 403 }],
    ['an administrator of the root company', ADMIN, { feedback: 201, issue: 201, app_trial: 201, subscription_change: 201, subscription_cancel: 201 }],
  ])('allows %s only the request types of that account', async (_who, me, expected) => {
    sessions['session_id=sara'] = { status: 200, me }
    for (const [type, status] of Object.entries(expected)) {
      resetFeedbackRateForTests()
      const answer = await post({ body: { ...GOOD, type } })
      expect([type, answer.status]).toEqual([type, status])
      if (status === 403) expect(answer.body.data).toEqual({ code: 'forbidden' })
    }
    expect(intakeCalls).toHaveLength(Object.values(expected).filter(status => status === 201).length)
  })

  it.each([
    ['in the root company', {}], ['in a branch', { is_root_company: false }], ['with a read-only account', { read_only: true }],
  ])('refuses vendor support the requests made in the customer name %s, and keeps its feedback', async (_where, change) => {
    sessions['session_id=sara'] = { status: 200, me: { ...ADMIN, role: 'vendor', ...change } }
    for (const type of ['app_trial', 'subscription_change', 'subscription_cancel']) {
      const { status, body } = await post({ body: { ...GOOD, type } })
      expect([type, status]).toEqual([type, 403])
      expect(body.data).toEqual({ code: 'support_cannot_decide' })
    }
    expect(intakeCalls).toHaveLength(0)
    for (const type of ['feedback', 'issue']) expect((await post({ body: { ...GOOD, type } })).status).toBe(201)
    expect(intakeCalls.map(call => call.body.type)).toEqual(['feedback', 'issue'])
  })

  it.each([
    ['an empty email and a login that is one', { email: '' }, { name: 'Sara Ahmad', email: 'sara@acme.test', login: 'sara@acme.test' }],
    ['an unusable email', { email: 'not-an-address' }, { name: 'Sara Ahmad', email: 'sara@acme.test', login: 'sara@acme.test' }],
    ['a name the contract refuses', { name: 'Sara\u202e' }, { name: 'sara@acme.test', email: 'sara@acme.test', login: 'sara@acme.test' }],
    ['a blank name and a login the contract refuses', { name: ' ', login: 'sa\u0007ra' }, { name: 'sara@acme.test', email: 'sara@acme.test', login: 'sara@acme.test' }],
  ])('sends a whole identity for %s', async (_case, change, user) => {
    sessions['session_id=sara'] = { status: 200, me: { ...ME, ...change } }
    expect((await post()).status).toBe(201)
    expect(intakeCalls[0]!.body.user).toEqual(user)
  })

  it('asks an account without a usable address to add one, sending nothing and counting nothing', async () => {
    sessions['session_id=sara'] = { status: 200, me: { ...ME, email: '', login: 'sara' } }
    for (let n = 0; n < 6; n++) {
      const { status, body } = await post()
      expect(status).toBe(422)
      expect(body.data).toEqual({ code: 'email_required', message: 'a valid email address is required' })
    }
    expect(intakeCalls).toHaveLength(0)
  })

  it('limits each user to five in ten minutes, and each user apart', async () => {
    for (let n = 0; n < 5; n++) expect((await post()).status).toBe(201)
    const limited = await post()
    expect(limited.status).toBe(429)
    expect(limited.body.data).toEqual({ code: 'rate_limited' })
    expect(intakeCalls).toHaveLength(5)
    expect((await post({ cookie: 'session_id=other' })).status).toBe(201)
  })

  it('holds no session body place while the intake hangs', async () => {
    // One sender more than the session pool has places, through the real admission.
    const senders = POOL_LIMITS.session.active + 1
    for (let n = 0; n < senders; n++) sessions[`session_id=hung${n}`] = { status: 200, me: { ...ME, id: 100 + n } }
    held = []
    const posts = Array.from({ length: senders }, (_, n) => post({ cookie: `session_id=hung${n}` }))
    try {
      await vi.waitFor(() => expect(held).toHaveLength(senders))
    } finally {
      for (const answer of held) answer()
      held = null
    }
    expect((await Promise.all(posts)).map(result => result.status)).toEqual(Array(senders).fill(201))
  })

  it('lets each user have one intake call in flight at a time', async () => {
    held = []
    const first = post()
    await vi.waitFor(() => expect(held).toHaveLength(1))
    const second = await post()
    expect(second.status).toBe(429)
    expect(second.body.data).toEqual({ code: 'rate_limited' })
    expect(intakeCalls).toHaveLength(1)
    held[0]!()
    held = null
    expect((await first).status).toBe(201)
    intakeReply = { status: 500, body: {} }
    expect((await post()).status).toBe(502)
    intakeReply = { status: 201, body: ANSWER }
    expect((await post()).status).toBe(201)
  })

  it('does not count a refused body against the limit', async () => {
    for (let n = 0; n < 6; n++) expect((await post({ body: { ...GOOD, type: 'nope' } })).status).toBe(422)
    expect((await post()).status).toBe(201)
  })

  it('answers every intake failure with the same 502 that carries nothing of the intake', async () => {
    const failures: (() => void)[] = [
      () => { intakeReply = { status: 404, body: {} } },
      () => { intakeReply = { status: 422, body: { code: 'invalid', message: SECRET_REASON } } },
      () => { intakeReply = { status: 500, body: { message: SECRET_REASON } } },
      () => { intakeReply = { status: 201, body: { ticket_number: 'HD-1' } } },
      () => { intakeReply = { status: 201, body: { ...ANSWER, internal_note: SECRET_REASON } } },
      () => { intakeReply = { status: 201, body: { ...ANSWER, follow_up_url: 'http://insecure.example.test/t' } } },
      () => { intakeReply = { status: 200, body: ANSWER } },
      () => { simulateTimeout = true },
      () => { config.feedbackIntakeUrl = 'http://127.0.0.1:1' },
    ]
    const answers = []
    for (const arrange of failures) {
      beforeEachReset()
      arrange()
      const { status, body, headers } = await post()
      expect(headers.get('set-cookie')).toBeNull()
      noLeak(body)
      answers.push({ status, data: body.data })
    }
    expect(answers.every(answer => answer.status === 502)).toBe(true)
    expect(new Set(answers.map(answer => JSON.stringify(answer))).size).toBe(1)
    expect(answers[0]!.data).toEqual({ code: 'feedback_unavailable' })
  })

  it('logs the status number of a refusal and never the key, the intake\'s text or the keys file', async () => {
    intakeReply = { status: 500, body: { message: SECRET_REASON } }
    await post()
    expect(logs.some(line => line.includes('500'))).toBe(true)
    noLeak(null)
  })

  it('makes one attempt, with a deadline, and never follows a redirect', async () => {
    intakeReply = { status: 503, body: {} }
    await post()
    expect(intakeCalls).toHaveLength(1)
    expect(intakeFetch?.redirect).toBe('error')
    expect(intakeFetch?.signal).toBeInstanceOf(AbortSignal)
  })

  it('forwards the UI language from the locale cookie as Accept-Language', async () => {
    await post({ headers: { cookie: 'session_id=sara; liwan-locale=en' }, cookie: null })
    await post({ headers: { cookie: 'session_id=sara' }, cookie: null })
    await post({ headers: { cookie: 'session_id=sara; liwan-locale=fr' }, cookie: null })
    expect(intakeCalls.map(call => call.headers['accept-language'])).toEqual(['en', 'ar', 'ar'])
  })
})

describe('feedback send through the egress proxy', () => {
  const HOST = 'intake.example.test'
  let origin: https.Server
  let proxy: http.Server
  let tunnels: { target: string; headers: http.IncomingHttpHeaders }[]
  let received: { headers: http.IncomingHttpHeaders; body: Record<string, unknown> }[]
  let originReply: { status: number; headers?: Record<string, string>; body: string }
  let proxyDenies = false
  const sockets = new Set<net.Socket>()
  const trusted = tls.getCACertificates('default')

  beforeAll(async () => {
    const key = join(dir, 'intake.key')
    const cert = join(dir, 'intake.crt')
    execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-keyout', key, '-out', cert, '-subj', `/CN=${HOST}`, '-addext', `subjectAltName=DNS:${HOST}`], { stdio: 'ignore' })
    // The test's own authority, trusted by this process only; the server code verifies the intake as in production.
    tls.setDefaultCACertificates([...trusted, readFileSync(cert, 'utf8')])
    origin = https.createServer({ key: readFileSync(key), cert: readFileSync(cert) }, async (req, res) => {
      const chunks: Buffer[] = []
      for await (const chunk of req) chunks.push(Buffer.from(chunk))
      received.push({ headers: req.headers, body: JSON.parse(Buffer.concat(chunks).toString()) })
      res.writeHead(originReply.status, originReply.headers)
      res.end(originReply.body)
    })
    proxy = http.createServer()
    proxy.on('connect', (req, client: net.Socket) => {
      tunnels.push({ target: req.url!, headers: req.headers })
      if (proxyDenies) return client.end('HTTP/1.1 403 Forbidden\r\n\r\n')
      const upstream = net.connect((origin.address() as { port: number }).port, '127.0.0.1', () => {
        client.write('HTTP/1.1 200 Connection Established\r\n\r\n')
        upstream.pipe(client).pipe(upstream)
      })
      for (const socket of [client, upstream]) sockets.add(socket.on('error', () => { client.destroy(); upstream.destroy() }))
    })
    await Promise.all([origin, proxy].map(server => new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))))
  })
  afterAll(async () => {
    tls.setDefaultCACertificates(trusted)
    for (const socket of sockets) socket.destroy()
    await Promise.all([origin, proxy].map(server => new Promise<void>(resolve => server.close(() => resolve()))))
  })
  beforeEach(() => {
    tunnels = []
    received = []
    proxyDenies = false
    originReply = { status: 201, body: JSON.stringify(ANSWER) }
    config.feedbackIntakeUrl = `https://${HOST}`
    config.feedbackIntakeProxyUrl = `http://127.0.0.1:${(proxy.address() as { port: number }).port}`
  })

  it('tunnels to the intake host on 443, and the key travels only inside TLS', async () => {
    const { status, body } = await post()
    expect(status).toBe(201)
    expect(body).toEqual(ANSWER)
    expect(tunnels.map(tunnel => tunnel.target)).toEqual([`${HOST}:443`])
    expect(tunnels[0]!.headers.authorization).toBeUndefined()
    expect(received[0]!.headers.authorization).toBe(`Bearer ${KEY_A}`)
    expect(received[0]!.body.subject).toBe(GOOD.subject)
  })

  it('answers the same 502 when the proxy refuses, the intake redirects or the answer is oversized', async () => {
    const failures: (() => void)[] = [
      () => { proxyDenies = true },
      () => { originReply = { status: 302, headers: { location: `https://${HOST}/elsewhere` }, body: '' } },
      () => { originReply = { status: 201, body: JSON.stringify({ ...ANSWER, next_step: 'x'.repeat(70 * 1024) }) } },
    ]
    for (const arrange of failures) {
      proxyDenies = false
      originReply = { status: 201, body: JSON.stringify(ANSWER) }
      arrange()
      const { status, body } = await post()
      expect(status).toBe(502)
      expect(body.data).toEqual({ code: 'feedback_unavailable' })
    }
    // One attempt each, and the redirect was not followed.
    expect(tunnels).toHaveLength(3)
    expect(received).toHaveLength(2)
    noLeak(null)
  })
})

// A failure case starts from a clean limit and a working intake, so the loop above measures the failure alone.
function beforeEachReset() {
  resetFeedbackRateForTests()
  intakeReply = { status: 201, body: ANSWER }
  simulateTimeout = false
  config.feedbackIntakeUrl = `http://127.0.0.1:${(intake.address() as { port: number }).port}`
}
