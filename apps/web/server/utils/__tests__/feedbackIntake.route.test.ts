import http from 'node:http'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, createError, defineEventHandler, getHeader, setResponseHeader, setResponseStatus, toNodeListener } from 'h3'
import { resetFeedbackKeysForTests, resetFeedbackRateForTests } from '../feedback-intake'

// Shared mode is the host binding of the request; these two stand in for the registry and the tenant transport.
const shared = vi.hoisted(() => ({ tenantId: null as string | null, me: null as unknown }))
vi.mock('../tenantRequest', () => ({ tenantRequest: () => (shared.tenantId ? { tenantId: shared.tenantId } : null) }))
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
let app: http.Server
let base: string
let dir: string
let keysFile: string
let config: Record<string, unknown>
let intakeReply: { status: number; body: unknown }
let intakeCalls: { headers: http.IncomingHttpHeaders; body: Record<string, unknown> }[] = []
let intakeFetch: { redirect?: RequestRedirect; signal?: AbortSignal | null } | null = null
let simulateTimeout = false
let sessions: Record<string, { status: number; me?: unknown }>
let logs: string[] = []
const realFetch = globalThis.fetch

const writeKeys = (keys: unknown) => writeFileSync(keysFile, typeof keys === 'string' ? keys : JSON.stringify(keys))

beforeAll(async () => {
  for (const [name, value] of Object.entries({ createError, defineEventHandler, getHeader, setResponseHeader, setResponseStatus })) vi.stubGlobal(name, value)
  vi.stubGlobal('useRuntimeConfig', () => config)
  vi.stubGlobal('$fetch', async (_url: string, options: { headers: { cookie: string } }) => {
    const session = Object.entries(sessions).find(([cookie]) => options.headers.cookie.includes(cookie))?.[1] ?? { status: 401 }
    if (session.status !== 200) throw Object.assign(new Error('upstream'), { statusCode: session.status })
    return session.me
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
    res.writeHead(intakeReply.status, { 'content-type': 'application/json', 'set-cookie': 'upstream=1', 'x-upstream-secret': SECRET_REASON })
    res.end(JSON.stringify(intakeReply.body))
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
  await Promise.all([intake, app].map(s => new Promise<void>(resolve => s.close(() => resolve()))))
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
    odooUrl: 'http://odoo.test',
  }
  intakeReply = { status: 201, body: ANSWER }
  intakeCalls = []
  intakeFetch = null
  simulateTimeout = false
  sessions = { 'sid=sara': { status: 200, me: ME }, 'sid=other': { status: 200, me: { ...ME, id: 8 } }, 'sid=readonly': { status: 200, me: { ...ME, id: 9, read_only: true } } }
  logs = []
  for (const level of ['log', 'info', 'warn', 'error'] as const) vi.spyOn(console, level).mockImplementation((...args: unknown[]) => { logs.push(args.map(String).join(' ')) })
})
afterEach(() => { vi.restoreAllMocks() })

type PostOptions = { cookie?: string | null; headers?: Record<string, string>; body?: unknown; raw?: string }
async function post({ cookie = 'sid=sara', headers = {}, body = GOOD, raw }: PostOptions = {}) {
  const res = await fetch(`${base}/send`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'sec-fetch-site': 'same-origin', ...(cookie ? { cookie } : {}), ...headers },
    body: raw ?? JSON.stringify(body),
  })
  return { status: res.status, body: await res.json().catch(() => null) as { data?: Record<string, unknown> } & Record<string, unknown>, headers: res.headers }
}
async function getConfig(cookie: string | null = 'sid=sara') {
  const res = await fetch(`${base}/config`, { headers: cookie ? { cookie } : {} })
  return { status: res.status, body: await res.json() as Record<string, unknown>, headers: res.headers }
}
const noLeak = (value: unknown) => {
  const text = JSON.stringify(value) + logs.join('\n')
  for (const secret of [KEY_A, KEY_B, SECRET_REASON, 'Bearer', config.feedbackIntakeKeysFile as string]) expect(text).not.toContain(secret)
}

describe('feedback config', () => {
  it('needs a session cookie', async () => {
    const { status, body } = await getConfig(null)
    expect(status).toBe(401)
    expect(body.data).toEqual({ code: 'unauthorized' })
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

  it('reads a keys file the operator replaced', async () => {
    writeKeys({ 'tenant-b': KEY_B })
    expect((await getConfig()).body).toEqual({ configured: false })
    writeKeys({ 'tenant-a': KEY_A, 'tenant-b': KEY_B })
    expect((await getConfig()).body).toEqual({ configured: true })
  })

  it('answers not configured on a customer-hosted install (non_saas)', async () => {
    sessions['sid=sara'] = { status: 200, me: { ...ME, commercial: { schema_version: 1, mode: 'non_saas', self_service_available: false } } }
    expect((await getConfig()).body).toEqual({ configured: false })
    sessions['sid=sara'] = { status: 200, me: { ...ME, commercial: { schema_version: 1, mode: 'saas', self_service_available: false } } }
    expect((await getConfig()).body).toEqual({ configured: true })
  })

  it('answers 401 for a cookie the session no longer honours', async () => {
    expect((await getConfig('sid=expired')).status).toBe(401)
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
    expect((await post({ cookie: 'sid=readonly' })).status).toBe(201)
  })

  it('answers 401 without a cookie or with a session that is not valid, and sends nothing', async () => {
    for (const cookie of [null, 'sid=expired']) {
      const { status, body } = await post({ cookie })
      expect(status).toBe(401)
      expect(body.data).toEqual({ code: 'unauthorized' })
    }
    expect(intakeCalls).toHaveLength(0)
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
    sessions['sid=sara'] = { status: 200, me: { ...ME, commercial: { schema_version: 1, mode: 'non_saas', self_service_available: false } } }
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

  it('answers 400 for a body that is not a JSON object and 413 past 16 KiB', async () => {
    for (const raw of ['not json', '[1]', 'null']) expect((await post({ raw })).status).toBe(400)
    expect((await post({ body: { ...GOOD, body: 'x'.repeat(17 * 1024) } })).status).toBe(413)
    expect(intakeCalls).toHaveLength(0)
  })

  it('limits each user to five in ten minutes, and each user apart', async () => {
    for (let n = 0; n < 5; n++) expect((await post()).status).toBe(201)
    const limited = await post()
    expect(limited.status).toBe(429)
    expect(limited.body.data).toEqual({ code: 'rate_limited' })
    expect(intakeCalls).toHaveLength(5)
    expect((await post({ cookie: 'sid=other' })).status).toBe(201)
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
    await post({ headers: { cookie: 'sid=sara; liwan-locale=en' }, cookie: null })
    await post({ headers: { cookie: 'sid=sara' }, cookie: null })
    await post({ headers: { cookie: 'sid=sara; liwan-locale=fr' }, cookie: null })
    expect(intakeCalls.map(call => call.headers['accept-language'])).toEqual(['en', 'ar', 'ar'])
  })
})

// A failure case starts from a clean limit and a working intake, so the loop above measures the failure alone.
function beforeEachReset() {
  resetFeedbackRateForTests()
  intakeReply = { status: 201, body: ANSWER }
  simulateTimeout = false
  config.feedbackIntakeUrl = `http://127.0.0.1:${(intake.address() as { port: number }).port}`
}
