import { actorLabelFor, call, signed } from './helpers.js'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { format } from 'node:util'
import { Pool, type PoolClient } from 'pg'
import { migrate } from '../../db.js'
import { removeAuditEvents } from '../../__tests__/helpers/audit-events.js'
import { testKeyring } from '../../__tests__/helpers/keyring.js'
import { AI_PROVIDER_ROUTES, aiProviderSourcesFromEnv, type AiProviderSources } from '../ai-provider.js'
import { expectRefusedWithout } from '../read/__tests__/refusal.js'
import { auditRows, grantedActor } from '../read/__tests__/workspace-fixtures.js'

// The routes are mounted with sources the tests control; `failNextRename` makes the next rename of the provider file fail.
const test = vi.hoisted(() => ({ sources: {} as AiProviderSources, failNextRename: false }))
vi.mock('../routes.js', async original => (await import('../read/__tests__/mount-routes.js')).withRoutes(await original<typeof import('../routes.js')>(), (await import('../ai-provider.js')).createAiProviderRoutes(() => test.sources)))
vi.mock('node:fs/promises', async (importOriginal) => {
  const actual = await importOriginal<typeof import('node:fs/promises')>()
  return {
    ...actual,
    rename: async (...args: Parameters<typeof actual.rename>) => {
      if (test.failNextRename) { test.failNextRename = false; throw Object.assign(new Error('EIO: i/o error'), { code: 'EIO' }) }
      return actual.rename(...args)
    },
  }
})

const ROOT = '/v1/platform/ai/provider'
const KEY = 'sk-platform-secret-sentinel-0123456789'
const PROVIDER_MESSAGE = 'provider-message-sentinel'
const SECRET = testKeyring(3)

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
const usageStream = () => new Response(`data: ${JSON.stringify({ choices: [], usage: { prompt_tokens: 9, completion_tokens: 1 } })}\n\ndata: [DONE]\n\n`, { status: 200, headers: { 'content-type': 'text/event-stream' } })
const provider = async (url: string) => (url.endsWith('/models') ? json({ data: [{ id: 'gpt-4o' }] }) : usageStream())
const refusing = (status: number) => async () => new Response(`${PROVIDER_MESSAGE} rejected ${KEY}`, { status })

/** A configuration with one OpenAI provider and one priced model, `routes` as given. */
const configuration = (routes: object = {}, over: object = {}) => ({
  margin_bps: 2000, providers: { oai: { preset: 'openai', api_key: KEY } },
  models: { mid: { provider: 'oai', model: 'gpt-4o', input_price: '2.5', output_price: '10' } }, routes, reason: 'Set up the platform provider', ...over,
})
const KEPT_KEY = { providers: { oai: { preset: 'openai' } } }

const EVERY_ROUTE: Array<[string, string, Record<string, unknown>]> = [
  ['', 'ai_provider.get', {}],
  ['/presets', 'ai_provider.presets', {}],
  ['/save', 'ai_provider.save', configuration()],
  ['/models', 'ai_provider.models', { provider: 'oai' }],
  ['/test', 'ai_provider.test', { provider: 'oai', model: 'gpt-4o' }],
  ['/redeliver', 'ai_provider.redeliver', { reason: 'The file was lost' }],
]

describe('platform AI provider routes', () => {
  it('are all POSTs under /v1/platform/ai/provider, need ai_provider.manage and name no target', () => {
    expect(AI_PROVIDER_ROUTES.map(route => route.name)).toEqual(EVERY_ROUTE.map(([, name]) => name))
    EVERY_ROUTE.forEach(([path], index) => {
      const route = AI_PROVIDER_ROUTES[index]!
      const match = route.pattern.exec(`${ROOT}${path}`)!
      expect([route.method, route.capability, route.target(match)]).toEqual(['POST', 'ai_provider.manage', null])
    })
  })

  it('are mounted on the platform API', async () => {
    const real = await vi.importActual<typeof import('../routes.js')>('../routes.js')
    expect(real.PLATFORM_ROUTES).toEqual(expect.arrayContaining([...AI_PROVIDER_ROUTES]))
  })

  it('read the key ring and the provider file from the environment, and refuse a relative path', () => {
    const env = { ADMIN_SECRET_KEYS: `k1:${'a'.repeat(48)}`, ADMIN_SECRET_KEY_ID: 'k1', LIWAN_AI_PLATFORM_PROVIDER_PATH: '/run/ai/platform-provider.json' }
    expect(aiProviderSourcesFromEnv(env)).toEqual({ keyring: { currentId: 'k1', secrets: new Map([['k1', Buffer.from('a'.repeat(48))]]) }, providerFilePath: '/run/ai/platform-provider.json' })
    expect(aiProviderSourcesFromEnv({})).toEqual({ keyring: undefined, providerFilePath: undefined })
    expect(() => aiProviderSourcesFromEnv({ LIWAN_AI_PLATFORM_PROVIDER_PATH: 'platform-provider.json' })).toThrow('operator paths must be absolute')
  })
})

const url = process.env.CONTROL_TEST_DATABASE_URL
if (url && new URL(url).pathname !== '/liwan_control_scratch_aiprovider') throw new Error('AI provider tests require their own scratch DB')

describe.skipIf(!url)('platform AI provider routes (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  let manager: number
  let managerLabel: string
  let dir: string
  /** Every answer and every log line of a test: none may hold a key, a sealed key or a provider's message. */
  let answers: string[] = []
  let logs: string[] = []

  const providerFile = () => join(dir, 'platform-provider.json')
  const ask = async (path: string, input: Record<string, unknown> = {}, db: Pool = pool) => {
    const answer = (await call(db, signed({ path: `${ROOT}${path}`, actor: manager, input })))!
    answers.push(JSON.stringify(answer))
    return answer as { status: number; data: any }
  }
  /** Saves the configuration unrouted, tests its model so the service may charge for it, then saves it routed: returns the last answer. */
  async function routedSave() {
    expect((await ask('/save', configuration())).status).toBe(200)
    expect((await ask('/test', { provider: 'oai', model: 'gpt-4o' })).data).toMatchObject({ ok: true, usage_reported: true })
    return ask('/save', configuration({ default: 'mid' }, KEPT_KEY))
  }
  const aiAudits = async () => (await pool.query("SELECT action, actor, subject, reason, metadata FROM audit_events WHERE action LIKE 'ai.platform_provider.%' ORDER BY created_at, id")).rows
  const storedRows = async () => ({
    config: (await pool.query('SELECT * FROM ai_provider_config')).rows, providers: (await pool.query('SELECT * FROM ai_provider ORDER BY id')).rows,
    models: (await pool.query('SELECT * FROM ai_model ORDER BY id')).rows, routes: (await pool.query('SELECT * FROM ai_route ORDER BY quality, capability')).rows,
  })
  const clearConfiguration = () => pool.query('TRUNCATE ai_route, ai_model, ai_provider, ai_provider_config')

  beforeAll(async () => {
    await migrate(pool)
    manager = await grantedActor(pool, 'ai_provider.manage')
    managerLabel = await actorLabelFor(pool, manager, 'ai_provider.manage')
  })
  afterAll(async () => {
    await clearConfiguration()
    await pool.end()
  })
  beforeEach(async () => {
    dir = await mkdtemp(join(tmpdir(), 'platform-ai-provider-'))
    test.sources = { keyring: SECRET, providerFilePath: providerFile(), fetch: provider }
    test.failNextRename = false
    answers = []
    logs = []
    for (const level of ['error', 'warn', 'info', 'log'] as const) vi.spyOn(console, level).mockImplementation((...args) => { logs.push(format(...args)) })
    await clearConfiguration()
    await removeAuditEvents(pool, "action LIKE 'ai.platform_provider.%'")
  })
  afterEach(async () => {
    vi.restoreAllMocks()
    const gate = (await pool.query('SELECT * FROM platform_audit_events WHERE actor_user_id=$1', [manager])).rows
    const written = [...answers, ...logs, JSON.stringify(await aiAudits()), JSON.stringify(gate)].join('\n')
    expect(written).not.toContain(KEY)
    expect(written).not.toContain(PROVIDER_MESSAGE)
    for (const row of (await pool.query('SELECT api_key_sealed FROM ai_provider WHERE api_key_sealed IS NOT NULL')).rows) {
      for (const encoding of ['hex', 'base64'] as const) expect(written).not.toContain((row.api_key_sealed as Buffer).toString(encoding))
      expect(written).not.toContain(JSON.stringify(row.api_key_sealed))
    }
    await rm(dir, { recursive: true, force: true })
  })

  it('refuses every route without the grant with 403 and an audit row, and does nothing', async () => {
    for (const [path, route, input] of EVERY_ROUTE) await expectRefusedWithout(pool, 'ai_provider.manage', `${ROOT}${path}`, route, null, input)
    expect((await ask('')).data).toEqual({ setting: null })
    expect(await aiAudits()).toEqual([])
  })

  it('reads the setting and the presets, takes no input for either and knows no other path', async () => {
    expect(await ask('')).toEqual({ status: 200, data: { setting: null } })
    const presets = await ask('/presets')
    expect(presets.data.total).toBe(11)
    expect(presets.data.items[0]).toMatchObject({ id: 'openai', base_url: 'https://api.openai.com/v1' })
    for (const path of ['', '/presets']) expect((await ask(path, { extra: 1 })).data).toMatchObject({ code: 'invalid' })
    expect((await ask('/delete')).status).toBe(404)
  })

  it('saves with the platform actor in the answer, the provider audit and the platform audit', async () => {
    const saved = await ask('/save', configuration())
    expect(saved.status).toBe(200)
    expect(saved.data.setting).toMatchObject({ revision: 1, updated_by: managerLabel, delivery: 'incomplete', providers: { oai: { key: { configured: true, last4: '6789' } } } })
    expect((await ask('')).data).toEqual(saved.data)
    expect(await aiAudits()).toEqual([expect.objectContaining({ action: 'ai.platform_provider.saved', actor: managerLabel, subject: 'platform-ai-provider', reason: 'Set up the platform provider' })])
    const gate = (await auditRows(pool, manager)).filter(row => row.route === 'ai_provider.save')
    expect(gate.map(row => [row.capability, row.target, row.result, row.status])).toEqual(expect.arrayContaining([['ai_provider.manage', null, 'authorized', null], ['ai_provider.manage', null, 'succeeded', 200]]))
  })

  it('lists models, tests, routes and delivers again, each audited with the platform actor', async () => {
    const routed = await routedSave()
    expect(routed.data.setting).toMatchObject({ revision: 2, delivery: 'delivered', routes: { default: 'mid' } })
    expect((await ask('/models', { provider: 'oai' })).data).toEqual({ items: [{ id: 'gpt-4o' }], total: 1 })
    await rm(providerFile())
    expect((await ask('/redeliver', { reason: 'The file was lost' })).data).toMatchObject({ outcome: 'written', setting: { delivery: 'delivered' } })
    expect(JSON.parse(await readFile(providerFile(), 'utf8'))).toMatchObject({ revision: 2, providers: { oai: { api_key: KEY } } })
    expect((await aiAudits()).map(row => [row.action.split('.').pop(), row.actor])).toEqual(
      ['saved', 'tested', 'saved', 'models_listed', 'redelivered'].map(action => [action, managerLabel]))
  })

  it('answers a provider that fails with its stable code only, a 502 of the vendor API as 409', async () => {
    await ask('/save', configuration())
    const failing = async (fetch: AiProviderSources['fetch']) => {
      test.sources = { ...test.sources, fetch }
      return { models: await ask('/models', { provider: 'oai' }), test: await ask('/test', { provider: 'oai', model: 'gpt-4o' }) }
    }
    const unauthorized = await failing(refusing(401))
    expect(unauthorized.models).toMatchObject({ status: 422, data: { code: 'provider_unauthorized' } })
    expect(unauthorized.test).toEqual({ status: 200, data: { ok: false, code: 'unauthorized' } })
    expect((await failing(refusing(503))).models).toMatchObject({ status: 409, data: { code: 'provider_error' } })
    const down = await failing(async () => { throw new TypeError(`${PROVIDER_MESSAGE} ${KEY}`) })
    expect(down.models).toMatchObject({ status: 409, data: { code: 'provider_unreachable' } })
    expect(down.test).toEqual({ status: 200, data: { ok: false, code: 'unreachable' } })
  })

  it('refuses bad input, an unknown provider, an internal endpoint and a missing key without echoing a key', async () => {
    for (const [path, , input] of EVERY_ROUTE.slice(2)) expect((await ask(path, { ...input, api_key: KEY })).data, path).toMatchObject({ code: 'invalid' })
    expect((await ask('/save', configuration({}, { providers: { oai: { preset: 'openai', api_key: `${KEY} x` } } }))).data).toMatchObject({ code: 'invalid' })
    for (const path of ['/models', '/test'] as const) {
      expect(await ask(path, { provider: 'oai', ...(path === '/test' ? { model: 'gpt-4o' } : {}) })).toMatchObject({ status: 422, data: { code: 'unknown_provider' } })
    }
    const internal = { c: { preset: 'custom', base_url: 'https://10.0.0.9/v1', api_key: KEY } }
    expect(await ask('/save', configuration({}, { providers: internal, models: {} }))).toMatchObject({ status: 422, data: { code: 'invalid_base_url' } })
    await ask('/save', configuration())
    await pool.query("UPDATE ai_provider SET api_key_sealed=NULL, api_key_last4=NULL WHERE id='oai'")
    expect((await ask('/test', { provider: 'oai', model: 'gpt-4o' })).data).toEqual({ ok: false, code: 'key_missing' })
    expect(await ask('/models', { provider: 'oai' })).toMatchObject({ status: 422, data: { code: 'api_key_required' } })
  })

  it('answers the refusals the vendor API gives 503 with 409 and the same code', async () => {
    const sources = test.sources
    test.sources = { ...sources, keyring: undefined }
    expect(await ask('/save', configuration())).toMatchObject({ status: 409, data: { code: 'secret_key_unavailable' } })
    test.sources = sources
    expect(await ask('/redeliver', { reason: 'Nothing stored' })).toMatchObject({ status: 409, data: { code: 'provider_incomplete' } })
    await routedSave()
    await rm(providerFile())
    test.sources = { ...sources, providerFilePath: undefined }
    expect(await ask('/redeliver', { reason: 'No file' })).toMatchObject({ status: 409, data: { code: 'provider_file_unconfigured' } })
    test.sources = { ...sources, keyring: testKeyring(9) }
    expect(await ask('/redeliver', { reason: 'Another ring' })).toMatchObject({ status: 409, data: { code: 'secret_key_unavailable' } })
    test.sources = { ...sources, providerFilePath: join(dir, 'missing', 'platform-provider.json') }
    expect(await ask('/redeliver', { reason: 'No directory' })).toMatchObject({ status: 409, data: { code: 'provider_file_unavailable' } })
    test.sources = sources
    const noAudit = { connect: () => pool.connect(), query: (sql: string, values?: unknown[]) => (sql.startsWith('INSERT INTO audit_events') ? Promise.reject(new Error('audit down')) : pool.query(sql, values)) } as unknown as Pool
    expect(await ask('/redeliver', { reason: 'Audit is down' }, noAudit)).toMatchObject({ status: 409, data: { code: 'audit_unavailable' } })
  })

  it('refuses a stored key the ring cannot open with secret_key_unavailable, audits it and leaks no key material', async () => {
    await ask('/save', configuration())
    const rows = await storedRows()
    let sent = 0
    test.sources = { ...test.sources, keyring: testKeyring(9), fetch: async url => { sent += 1; return provider(url) } }
    const refused = { status: 409, data: { code: 'secret_key_unavailable', message: 'secret_key_unavailable' } }
    expect(await ask('/models', { provider: 'oai' })).toEqual(refused)
    expect(await ask('/test', { provider: 'oai', model: 'gpt-4o' })).toEqual(refused)
    expect(await ask('/save', configuration({}, KEPT_KEY))).toEqual(refused)
    expect(sent).toBe(0)
    expect(await storedRows()).toEqual(rows)
    expect((await aiAudits()).slice(1).map(row => [row.action.split('.').pop(), row.metadata.outcome])).toEqual([['models_listed', 'secret_key_unavailable'], ['tested', 'secret_key_unavailable']])
  })

  it('leaves the rows and the provider file as they were when the file write fails', async () => {
    await routedSave()
    const rows = await storedRows(), file = await readFile(providerFile(), 'utf8'), audits = await aiAudits()
    test.failNextRename = true
    expect(await ask('/save', configuration({ default: 'mid' }, { ...KEPT_KEY, margin_bps: 1111 }))).toMatchObject({ status: 409, data: { code: 'provider_file_unavailable' } })
    expect(test.failNextRename).toBe(false)
    expect(await storedRows()).toEqual(rows)
    expect(await readFile(providerFile(), 'utf8')).toBe(file)
    expect(await aiAudits()).toEqual(audits)
  })

  it('puts the previous provider file back when the commit fails after the file was replaced', async () => {
    await routedSave()
    const rows = await storedRows(), file = await readFile(providerFile(), 'utf8'), audits = await aiAudits()
    let fileAtCommit = ''
    const failingCommit = (client: PoolClient) => {
      let saving = false
      return {
        release: (broken?: boolean) => client.release(broken),
        query: async (sql: string, values?: unknown[]) => {
          if (sql.startsWith('INSERT INTO ai_provider_config')) saving = true
          if (sql === 'COMMIT' && saving) { fileAtCommit = await readFile(providerFile(), 'utf8'); throw new Error('commit connection lost') }
          return client.query(sql, values)
        },
      }
    }
    const failing = { query: (sql: string, values?: unknown[]) => pool.query(sql, values), connect: async () => failingCommit(await pool.connect()) } as unknown as Pool
    expect(await ask('/save', configuration({ default: 'mid' }, { ...KEPT_KEY, margin_bps: 1111 }), failing)).toMatchObject({ status: 503, data: { code: 'service_unavailable' } })
    expect(JSON.parse(fileAtCommit)).toMatchObject({ margin_bps: 1111 })
    expect(await storedRows()).toEqual(rows)
    expect(await readFile(providerFile(), 'utf8')).toBe(file)
    expect(await aiAudits()).toEqual(audits)
  })
})
