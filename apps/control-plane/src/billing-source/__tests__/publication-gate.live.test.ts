import { createHash, randomUUID } from 'node:crypto'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Pool } from 'pg'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { url } from '../../__tests__/commercial-helpers.js'
import { runAdminCli } from '../../__tests__/helpers/admin-cli.js'
import { RUNTIME_ROLE, roleUrl } from '../../__tests__/helpers/control-roles.js'
import { vendorSession } from '../../__tests__/helpers/vendor-session.js'
import { createRelease } from '../../commercial/catalog-releases.js'
import { migrate } from '../../db.js'
import { createApp } from '../../http.js'
import { seedSubscription } from './source-support.js'
import { MAPPING, NO_PRODUCTS, PULL_INTERVAL_MS } from './support.js'

const suite = url ? describe : describe.skip
const repositoryRoot = fileURLToPath(new URL('../../../../..', import.meta.url))
const sourceBytes = readFileSync(join(repositoryRoot, 'deploy/catalog/solutions/platform_v5.json'))
const SOURCE_URL = 'https://liwan-source.example.test'
const SUBSCRIPTION = 41
const REFUSED = {
  code: 'module_declaration_blocked', message: 'module_declaration_blocked', affected_count: 1,
  issues: [{ code: 'module_declaration_blocked', field: 'hr.shifts', affected_count: 1 }],
  detail: { app: 'people', feature: 'hr.shifts', subscriptions: '1' },
}

const REMOVED = { code: 'catalog_feature_removed', message: 'catalog_feature_removed: hr.former of people is used by 1 subscription(s)', affected_count: 1 }
const LIMIT_REMOVED = { code: 'catalog_limit_removed', message: 'catalog_limit_removed: hr.former_limit of people is set on the lines of 1 subscription(s)', affected_count: 1 }

// A database of its own: the releases created here become the newest one, which every other suite compiles against.
suite('a catalog release and the stored lines it would close a capability for', () => {
  const dbName = `liwan_control_scratch_modulegate${randomUUID().slice(0, 8)}`
  const withDb = (name: string) => { const target = new URL(url!); target.pathname = `/${name}`; return target.toString() }
  const onAdmin = async (sql: string) => { const admin = new Pool({ connectionString: withDb('postgres') }); try { await admin.query(sql) } finally { await admin.end() } }
  const config = { installationId: 'module-gate-test', key: 'synthetic-module-gate-key-'.repeat(3), inventoryPath: '/unused', stateDir: '/unused', repositoryRoot, python: 'python3' }
  const billingSource = { sourceUrl: SOURCE_URL, mapping: MAPPING, pullIntervalMs: PULL_INTERVAL_MS, alertAfterMs: PULL_INTERVAL_MS }
  const directory = mkdtempSync(join(tmpdir(), 'liwan-module-gate-'))
  const mappingPath = join(directory, 'mapping.json')
  const servers: ReturnType<typeof createApp>[] = []
  let created = false
  let pool: Pool
  let origin: string, unmappedOrigin: string, runtimeUrl: string, headers: (method: string, path: string, body?: string) => Record<string, string>

  async function listen(app: ReturnType<typeof createApp>): Promise<string> {
    servers.push(app)
    await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve))
    const address = app.address(); if (!address || typeof address === 'string') throw Error('No address')
    return `http://127.0.0.1:${address.port}`
  }
  beforeAll(async () => {
    await onAdmin(`CREATE DATABASE ${dbName}`); created = true
    pool = new Pool({ connectionString: withDb(dbName), max: 4 })
    await migrate(pool)
    runtimeUrl = await roleUrl(url!, RUNTIME_ROLE, dbName)
    writeFileSync(mappingPath, JSON.stringify(MAPPING))
    headers = (await vendorSession(pool, config.installationId, ['owner'], { key: config.key })).headers
    origin = await listen(createApp(pool, { ...config, billingSource }))
    unmappedOrigin = await listen(createApp(pool, config))
  })
  // The newest release has shifts in the base of people; the publishable catalog declares it a module, and the stored line does not list it.
  beforeEach(async () => {
    await releaseEarlier(people => { delete people.feature_modules['hr.shifts'] })
    await store(['hr.warnings'])
  })
  afterAll(async () => {
    rmSync(directory, { recursive: true, force: true })
    for (const server of servers) await new Promise<void>(resolve => server.close(() => resolve()))
    await pool?.end()
    if (created) await onAdmin(`DROP DATABASE ${dbName}`)
  })

  async function addEntry(version: string, status: 'validated' | 'published', bytes = sourceBytes): Promise<string> {
    const id = randomUUID()
    await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256,published_at) VALUES($1,$2,$3,$4,$5,CASE WHEN $3='published' THEN now() END)",
      [id, version, status, JSON.parse(bytes.toString('utf8')), createHash('sha256').update(bytes).digest('hex')])
    return id
  }
  /** Makes the newest release one of whose applications, people unless named, differs from the publishable catalog. */
  async function releaseEarlier(change: (app: { features: string[]; feature_modules: Record<string, unknown> }) => void, id = 'people') {
    const solution = JSON.parse(sourceBytes.toString('utf8'))
    change(solution.tiers.find((tier: { id: string }) => tier.id === id))
    const version = `earlier-${randomUUID()}`
    await addEntry(version, 'published', Buffer.from(JSON.stringify(solution)))
    await createRelease(pool, { issuer: 'module-gate-test', actorUid: 7 }, { catalog_version: version, reason: 'module gate tests' }, NO_PRODUCTS)
  }
  async function store(options: string[] | undefined, status: 'active' | 'suspended' | 'ended' = 'active', limits?: Record<string, number>) {
    await pool.query('DELETE FROM billing_source_subscriptions WHERE subscription_id=$1', [SUBSCRIPTION])
    await seedSubscription(pool, { id: SUBSCRIPTION, status, lines: [{ product_code: 'APP-PEOPLE', quantity: 1, free_until: null, ...(options ? { options } : {}), ...(limits ? { limits } : {}) }] })
  }
  const releasesOf = async (version: string) => (await pool.query('SELECT 1 FROM catalog_releases WHERE catalog_version=$1', [version])).rowCount
  async function post(base: string, path: string, input: Record<string, string>) {
    const body = JSON.stringify({ ...input, reason: 'Module gate test' })
    const response = await fetch(base + path, { method: 'POST', body, headers: { ...headers('POST', path, body), 'content-type': 'application/json' } })
    return { status: response.status, body: await response.json() }
  }
  const release = (base: string, version: string) => post(base, '/v1/commercial/catalog/releases', { catalog_version: version })
  const entryOf = async (version: string) => (await pool.query('SELECT id,status,published_at FROM catalog_entries WHERE version=$1', [version])).rows
  const sync = (version: string) => runAdminCli(['catalog-sync', version, 'Module gate test'], {
    databaseUrl: runtimeUrl, installationId: 'module-gate-cli-test', repositoryRoot,
    env: { LIWAN_BILLING_SOURCE_MAPPING: mappingPath, LIWAN_SOURCE_URL: SOURCE_URL, LIWAN_BILLING_SOURCE_KEY: `liwan_sk_${'A'.repeat(43)}` },
  })
  /** A refused catalog-sync: the version stays published without a release, and one audit row says why. Returns the entry. */
  async function expectSyncRefused(version: string, stderr: string, metadata: Record<string, unknown>) {
    const refused = await sync(version)
    expect(refused.stderr).toBe(stderr)
    expect(refused.code).toBe(1)
    const published = await entryOf(version)
    expect(published).toEqual([{ id: expect.any(String), status: 'published', published_at: expect.any(Date) }])
    expect(await releasesOf(version)).toBe(0)
    expect((await pool.query("SELECT metadata FROM audit_events WHERE action='catalog.sync_failed' AND subject=$1", [version])).rows).toEqual([{ metadata }])
    return published
  }
  async function expectSynced(version: string, published: unknown[]) {
    const synced = await sync(version)
    expect(synced.stderr).toBe('')
    expect(synced.code).toBe(0)
    expect(JSON.parse(synced.stdout)).toMatchObject({ status: 'synced', version })
    expect(await entryOf(version)).toEqual(published)
    expect(await releasesOf(version)).toBe(1)
  }

  it('the release route refuses until the line lists the module', async () => {
    const version = `http-${randomUUID()}`
    await addEntry(version, 'published')
    const releaseAudits = async () => (await pool.query("SELECT count(*)::int AS count FROM audit_events WHERE action='catalog_release.created'")).rows[0].count as number
    const before = await releaseAudits()
    expect(await release(origin, version)).toEqual({ status: 422, body: REFUSED })
    expect(await releasesOf(version)).toBe(0)
    expect(await releaseAudits()).toBe(before)

    await store(['hr.warnings', 'hr.shifts'])
    expect(await release(origin, version)).toMatchObject({ status: 201, body: { version } })
    expect(await releasesOf(version)).toBe(1)
    expect(await releaseAudits()).toBe(before + 1)
  }, 60_000)

  it('the release route names the missing mapping where stored options cannot be read', async () => {
    const version = `unmapped-${randomUUID()}`
    await addEntry(version, 'published')
    expect(await release(unmappedOrigin, version)).toEqual({ status: 409, body: { code: 'billing_source_mapping_missing', message: 'billing_source_mapping_missing' } })
    expect(await releasesOf(version)).toBe(0)
  }, 60_000)

  it.each([['with a mapping', () => origin, 422], ['without a mapping', () => unmappedOrigin, 409]])('a suspended subscription still counts and an ended one does not, %s', async (_case, base, refusal) => {
    const version = `ended-${randomUUID()}`
    await addEntry(version, 'published')
    await store(['hr.warnings'], 'suspended')
    expect((await release(base(), version)).status).toBe(refusal)
    await store(['hr.warnings'], 'ended')
    expect((await release(base(), version)).status).toBe(201)
  }, 60_000)

  it('publishing the version is not refused by this rule, only its release is', async () => {
    const version = `publish-${randomUUID()}`
    const id = await addEntry(version, 'validated')
    expect(await post(origin, `/v1/catalog/${id}/publish`, {})).toMatchObject({ status: 200, body: { status: 'published' } })
    expect(await release(origin, version)).toEqual({ status: 422, body: REFUSED })
  }, 60_000)

  it('catalog-sync leaves a refused version published without a release, and a rerun creates it once the line lists the module', async () => {
    const version = `sync-${randomUUID()}`
    const published = await expectSyncRefused(version, 'module_declaration_blocked: hr.shifts of people is missing from the options of 1 subscription(s)\n',
      { code: 'module_declaration_blocked', affected_count: 1, issues: REFUSED.issues })
    await store(['hr.warnings', 'hr.shifts'])
    await expectSynced(version, published)
  }, 120_000)

  // The newest release has one more boolean in people than the publishable catalog.
  describe('a feature the release removes from an application', () => {
    beforeEach(() => releaseEarlier(people => { people.features.push('boolean:hr.former') }))

    it.each<[string, string[] | undefined]>([['without options', undefined], ['with options', ['hr.shifts']]])('the release route refuses while a subscription that has not ended has a line of it %s', async (_case, options) => {
      const version = `removed-${randomUUID()}`
      await addEntry(version, 'published')
      for (const status of ['active', 'suspended'] as const) {
        await store(options, status)
        expect(await release(origin, version)).toEqual({ status: 409, body: REMOVED })
        expect(await releasesOf(version)).toBe(0)
      }
      await store(options, 'ended')
      expect(await release(origin, version)).toMatchObject({ status: 201, body: { version } })
      expect(await releasesOf(version)).toBe(1)
    }, 60_000)

    it('the release route names the missing mapping while any subscription has not ended', async () => {
      const version = `removed-unmapped-${randomUUID()}`
      await addEntry(version, 'published')
      await store(undefined)
      expect(await release(unmappedOrigin, version)).toEqual({ status: 409, body: { code: 'billing_source_mapping_missing', message: 'billing_source_mapping_missing' } })
      expect(await releasesOf(version)).toBe(0)
      await store(undefined, 'ended')
      expect((await release(unmappedOrigin, version)).status).toBe(201)
    }, 60_000)

    it('catalog-sync leaves a refused version published without a release, and a rerun creates it once the subscription ended', async () => {
      const version = `sync-removed-${randomUUID()}`
      await store(undefined)
      const published = await expectSyncRefused(version, `${REMOVED.message}\n`, { code: 'catalog_feature_removed', affected_count: 1 })
      await store(undefined, 'ended')
      await expectSynced(version, published)
    }, 120_000)
  })

  // The newest release has one more limit in people than the publishable catalog.
  describe('a limit the release removes from an application', () => {
    const former = { 'hr.former_limit': 3 }
    beforeEach(() => releaseEarlier(people => { people.features.push('limit:hr.former_limit') }))

    it('the release route refuses while a subscription that has not ended sets it', async () => {
      const version = `limit-removed-${randomUUID()}`
      await addEntry(version, 'published')
      for (const status of ['active', 'suspended'] as const) {
        await store(undefined, status, former)
        expect(await release(origin, version)).toEqual({ status: 409, body: LIMIT_REMOVED })
        expect(await releasesOf(version)).toBe(0)
      }
      await store(undefined, 'ended', former)
      expect(await release(origin, version)).toMatchObject({ status: 201, body: { version } })
      expect(await releasesOf(version)).toBe(1)
    }, 60_000)

    it('the release route names the missing mapping only while a line sets the limit', async () => {
      const version = `limit-unmapped-${randomUUID()}`
      await addEntry(version, 'published')
      await store(undefined, 'active', former)
      expect(await release(unmappedOrigin, version)).toEqual({ status: 409, body: { code: 'billing_source_mapping_missing', message: 'billing_source_mapping_missing' } })
      expect(await releasesOf(version)).toBe(0)
      await store(undefined, 'active', { 'hr.other_limit': 3 })
      expect((await release(unmappedOrigin, version)).status).toBe(201)
    }, 60_000)

    it('catalog-sync leaves a refused version published without a release, and a rerun creates it once no line sets the limit', async () => {
      const version = `sync-limit-${randomUUID()}`
      await store(undefined, 'active', former)
      const published = await expectSyncRefused(version, `${LIMIT_REMOVED.message}\n`, { code: 'catalog_limit_removed', affected_count: 1 })
      await store(undefined)
      await expectSynced(version, published)
    }, 120_000)
  })

  it.each([['with a mapping', () => origin], ['without a mapping', () => unmappedOrigin]])('the release route refuses a feature removed from the base application while any subscription has not ended, %s', async (_case, base) => {
    await store(undefined, 'ended')
    await releaseEarlier(core => { core.features.push('boolean:former.enabled') }, 'core')
    await store(undefined)
    const version = `removed-core-${randomUUID()}`
    await addEntry(version, 'published')
    expect(await release(base(), version)).toEqual({ status: 409, body: { ...REMOVED, message: 'catalog_feature_removed: former.enabled of core is included for every subscription, now 1 subscription(s)' } })
    expect(await releasesOf(version)).toBe(0)
    await store(undefined, 'ended')
    expect((await release(base(), version)).status).toBe(201)
  }, 60_000)
})
