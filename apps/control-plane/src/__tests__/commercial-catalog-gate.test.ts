import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { insertDraft } from '../commercial/agreement-records.js'
import { Pool } from 'pg'
import { createHash, randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { runAdminCli } from './helpers/admin-cli.js'
import { createApp } from '../http.js'
import { assertCatalogCompatible, CatalogGateError } from '../commercial/catalog-gate.js'
import { recordUsage } from '../commercial/usage.js'
import { url, client, monthly } from './commercial-helpers.js'
import { dealDesk, type DealDesk } from './helpers/agreements.js'
import { vendorSession } from './helpers/vendor-session.js'

const suite = url ? describe.sequential : describe.skip
// The CLI refuses a superuser URL, so it connects as the runtime role the migrated scratch database grants.
let runtimeUrl = ''
const repositoryRoot = fileURLToPath(new URL('../../../..', import.meta.url))
const REASON = 'Catalog compatibility gate test'
type SolutionJson = {
  schema_version: number
  descriptor_grammar: string
  id: string
  name: string
  description?: string
  industry: string
  base_modules: string[]
  tiers: Array<{
    id: string
    name: string
    description?: string
    sellable?: boolean
    modules: string[]
    features: string[]
  }>
}

const runCli = (args: string[], env: Record<string, string | undefined> = {}) => runAdminCli(args, { databaseUrl: runtimeUrl, installationId: 'catalog-gate-cli-test', repositoryRoot, env })

async function expectCatalogGateError(
  fn: () => Promise<unknown>,
  expectedCode: string,
  expectedAffectedCount: number,
): Promise<CatalogGateError> {
  try {
    await fn()
  } catch (error) {
    expect(error).toBeInstanceOf(CatalogGateError)
    const gate = error as CatalogGateError
    expect(gate.code).toBe(expectedCode)
    expect(gate.status).toBe(409)
    expect(gate.affected_count).toBe(expectedAffectedCount)
    return gate
  }
  throw new Error(`Expected CatalogGateError(${expectedCode}, ${expectedAffectedCount}), but promise resolved`)
}

suite('commercial catalog compatibility gate & catalog-sync', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  const api = client(pool)
  let desk: DealDesk
  const httpConfig = {
    installationId: 'catalog-gate-http-test',
    key: 'synthetic-catalog-gate-key-'.repeat(3),
    inventoryPath: '/unused',
    stateDir: '/unused',
    repositoryRoot,
    python: 'python3',
  }
  let server: ReturnType<typeof createApp> | undefined
  let origin: string
  let authHeaders: (method: string, path: string, body?: string) => Record<string, string>
  let baseSolution: SolutionJson
  let platformV5Bytes: Buffer
  let platformV5Sha256: string

  const cloneBase = (): SolutionJson => JSON.parse(JSON.stringify(baseSolution))

  async function cleanTables() {
    await pool.query(`
      TRUNCATE
        usage_snapshots,
        subscriptions,
        subscription_revisions,
        orders,
        invoices,
        catalog_releases,
        catalog_entries,
        customers,
        tenants,
        audit_events
      CASCADE
    `)
  }

  async function httpPost(path: string, body: Record<string, unknown>) {
    const raw = JSON.stringify(body)
    const response = await fetch(origin + path, {
      method: 'POST',
      body: raw,
      headers: { ...authHeaders('POST', path, raw), 'content-type': 'application/json' },
    })
    return { status: response.status, body: await response.json() as Record<string, any> }
  }

  async function seedRelease(solution: SolutionJson, version = `gate-${randomUUID()}`) {
    const raw = JSON.stringify(solution)
    await pool.query(
      "INSERT INTO catalog_entries(id,version,status,solution,source_sha256,published_at) VALUES($1,$2,'published',$3,$4,now())",
      [randomUUID(), version, solution, createHash('sha256').update(raw).digest('hex')],
    )
    const res = await api('POST', '/catalog/releases', { catalog_version: version, reason: REASON })
    expect(res.status, JSON.stringify(res.body)).toBe(201)
    return res.body as any
  }

  /**
   * A customer that runs these applications of a release. `limits` are the limits a subscription converted from before agreements names for itself: they
   * stand in its snapshot and in what it is granted, whatever the catalog says.
   */
  async function seedActiveSubscription(release: { id: string }, apps: string[], limits: Record<string, number | null> = {}) {
    const customer = await desk.customer()
    const { order } = await desk.sell(customer.id, { catalog_release_id: release.id, apps, users: 1 })
    await desk.settle(order.id)
    if (Object.keys(limits).length) {
      await pool.query('ALTER TABLE subscription_revisions DISABLE TRIGGER USER')
      await pool.query(`UPDATE subscription_revisions SET snapshot=jsonb_set(jsonb_set(snapshot,'{limits}',$2::jsonb),'{entitlement,features}',(snapshot#>'{entitlement,features}')||$2::jsonb) WHERE id=$1`,
        [order.target_revision_id, JSON.stringify(limits)])
      await pool.query('ALTER TABLE subscription_revisions ENABLE TRIGGER USER')
    }
    return { tenantId: customer.tenant, customerId: customer.id }
  }

  beforeAll(async () => {
    desk = await dealDesk(pool)
    runtimeUrl = await roleUrl(url!, RUNTIME_ROLE)
    platformV5Bytes = await readFile(join(repositoryRoot, 'deploy/catalog/solutions/platform_v5.json'))
    platformV5Sha256 = createHash('sha256').update(platformV5Bytes).digest('hex')
    baseSolution = JSON.parse(platformV5Bytes.toString('utf8')) as SolutionJson

    authHeaders = (await vendorSession(pool, httpConfig.installationId, ['owner'], { key: httpConfig.key })).headers
    server = createApp(pool, httpConfig)
    await new Promise<void>(resolve => server!.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('HTTP server failed to bind')
    origin = `http://127.0.0.1:${address.port}`
  })

  beforeEach(async () => {
    await cleanTables()
  })

  afterAll(async () => {
    await cleanTables()
    if (server) await new Promise<void>(resolve => server!.close(() => resolve()))
    await pool.end()
  })

  /** An issued agreement for these applications that waits for the renewal day. */
  async function promise(customerId: string, release: { id: string }, apps: string[]) {
    const id = await insertDraft(pool, { customer_id: customerId, seller: desk.seller, terms: { catalog_release_id: release.id, apps, users: 1, storage_mb: 10240, extra_branches: 0, ai_allowance_units: null,
      trial_days: 0, cadence: monthly, term_months: null, end_date: '2030-01-01', recurring_minor: 10000, setup_fee_minor: 0, currency: 'SAR', exponent: 2, starts: 'renewal' } })
    await pool.query("UPDATE agreements SET status='issued',issued_at=now(),issue_key=gen_random_uuid() WHERE id=$1", [id])
  }

  it('refuses removing an application owned by an active subscription, or promised by an agreement that waits to start (catalog_app_in_use)', async () => {
    const release = await seedRelease(cloneBase())
    const { customerId } = await seedActiveSubscription(release, ['projects'])

    const dropProjects = cloneBase()
    dropProjects.tiers = dropProjects.tiers.filter(t => t.id !== 'projects')
    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, dropProjects, 'drop-projects'),
      'catalog_app_in_use',
      1,
    )

    // Nobody runs `crm` until an agreement that waits for the renewal names it.
    const dropCrm = cloneBase()
    dropCrm.tiers = dropCrm.tiers.filter(t => t.id !== 'crm')
    await expect(assertCatalogCompatible(pool, dropCrm, 'drop-crm')).resolves.toBeUndefined()
    await promise(customerId, release, ['crm', 'projects'])
    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, dropCrm, 'drop-crm-promised'),
      'catalog_app_in_use',
      1,
    )

    // Dropping an unused app (`finance`) passes cleanly.
    const dropFinance = cloneBase()
    dropFinance.tiers = dropFinance.tiers.filter(t => t.id !== 'finance')
    await expect(assertCatalogCompatible(pool, dropFinance, 'drop-unused-finance')).resolves.toBeUndefined()
  })

  it('refuses removing a boolean feature granted on an active subscription (catalog_feature_removed)', async () => {
    const release = await seedRelease(cloneBase())
    await seedActiveSubscription(release, ['projects'])

    const dropEvm = cloneBase()
    const projectsTier = dropEvm.tiers.find(t => t.id === 'projects')!
    projectsTier.features = projectsTier.features.filter(f => f !== 'boolean:pmo.evm')
    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, dropEvm, 'drop-pmo-evm'),
      'catalog_feature_removed',
      1,
    )

    // Removing a core boolean granted on the active subscription (`boolean:ai.knowledge`) -> affected_count = 1.
    const dropAiKnowledge = cloneBase()
    const coreTier = dropAiKnowledge.tiers.find(t => t.id === 'core')!
    coreTier.features = coreTier.features.filter(f => f !== 'boolean:ai.knowledge')
    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, dropAiKnowledge, 'drop-ai-knowledge'),
      'catalog_feature_removed',
      1,
    )
  })

  it('refuses removing a non-derived limit key an active subscription runs on (catalog_limit_removed)', async () => {
    const initial = cloneBase()
    const projectsInit = initial.tiers.find(t => t.id === 'projects')!
    projectsInit.features = projectsInit.features.map(f => f === 'limit:projects.max_projects' ? 'limit:projects.max_projects:10' : f)

    const release = await seedRelease(initial)
    await seedActiveSubscription(release, ['projects'], { 'ai.assist.monthly': 100 })

    const dropProjectsLimit = cloneBase()
    const projectsTier = dropProjectsLimit.tiers.find(t => t.id === 'projects')!
    projectsTier.features = projectsTier.features.filter(f => !f.startsWith('limit:projects.max_projects'))
    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, dropProjectsLimit, 'drop-projects-limit'),
      'catalog_limit_removed',
      1,
    )

    // A platform limit counts too.
    const dropAiLimit = cloneBase()
    const coreTier = dropAiLimit.tiers.find(t => t.id === 'core')!
    coreTier.features = coreTier.features.filter(f => !f.startsWith('limit:ai.assist.monthly'))
    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, dropAiLimit, 'drop-ai-assist-limit'),
      'catalog_limit_removed',
      1,
    )

    // With no active subscription left, nothing holds it.
    await pool.query("UPDATE subscriptions SET state='cancelled', revision=revision+1")
    await expect(assertCatalogCompatible(pool, dropAiLimit, 'drop-ai-assist-unused')).resolves.toBeUndefined()
  })

  it('refuses lowering a limit ceiling below fresh usage or when usage is missing/stale, and passes when all fresh snapshots fit (catalog_limit_below_usage)', async () => {
    const initial = cloneBase()
    const projectsInit = initial.tiers.find(t => t.id === 'projects')!
    projectsInit.features = projectsInit.features.map(f => f === 'limit:projects.max_projects' ? 'limit:projects.max_projects:10' : f)

    const release = await seedRelease(initial)

    const subA = await seedActiveSubscription(release, ['projects'])
    const subB = await seedActiveSubscription(release, ['projects'])
    const subC = await seedActiveSubscription(release, ['projects'])

    const lowered = cloneBase()
    const projectsLowered = lowered.tiers.find(t => t.id === 'projects')!
    projectsLowered.features = projectsLowered.features.map(f => f === 'limit:projects.max_projects' ? 'limit:projects.max_projects:5' : f)

    // All 3 tenants have MISSING usage_snapshots rows -> never treated as zero -> affected_count = 3.
    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, lowered, 'lower-all-missing'),
      'catalog_limit_below_usage',
      3,
    )

    // Tenant A has fresh usage ABOVE ceiling (8 > 5); Tenant B has a STALE row with usage below ceiling (2 <= 5); Tenant C is still missing -> affected_count = 3.
    await recordUsage(pool, {
      tenant_id: subA.tenantId,
      observed_at: new Date(),
      metrics: { 'projects.max_projects': 8 },
      limit_gates: { 'projects.max_projects': ['pmo.enabled'] },
      source: 'gate-test',
    })
    await pool.query(
      `INSERT INTO usage_snapshots(tenant_id, observed_at, freshness, metrics, source)
       VALUES($1, now(), 'stale', $2::jsonb, 'gate-test')`,
      [subB.tenantId, JSON.stringify({ 'projects.max_projects': 2 })],
    )
    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, lowered, 'lower-fresh-stale-missing'),
      'catalog_limit_below_usage',
      3,
    )

    // Give Tenant B and Tenant C fresh snapshots within the new ceiling (5 and 0); only Tenant A (fresh 8 > 5) fails -> affected_count = 1.
    await recordUsage(pool, {
      tenant_id: subB.tenantId,
      observed_at: new Date(Date.now() + 1000),
      metrics: { 'projects.max_projects': 5 },
      limit_gates: { 'projects.max_projects': ['pmo.enabled'] },
      source: 'gate-test',
    })
    await recordUsage(pool, {
      tenant_id: subC.tenantId,
      observed_at: new Date(),
      metrics: { 'projects.max_projects': 0 },
      limit_gates: { 'projects.max_projects': ['pmo.enabled'] },
      source: 'gate-test',
    })
    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, lowered, 'lower-one-over'),
      'catalog_limit_below_usage',
      1,
    )

    // Replacing Tenant A's latest snapshot with a STALE row (even with usage 1 <= 5) still refuses -> affected_count = 1.
    await pool.query(
      `INSERT INTO usage_snapshots(tenant_id, observed_at, freshness, metrics, source)
       VALUES($1, now() + interval '2 seconds', 'stale', $2::jsonb, 'gate-test')`,
      [subA.tenantId, JSON.stringify({ 'projects.max_projects': 1 })],
    )
    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, lowered, 'lower-one-stale'),
      'catalog_limit_below_usage',
      1,
    )

    // Once Tenant A also has a fresh snapshot within the new ceiling (4 <= 5), the gate passes.
    await recordUsage(pool, {
      tenant_id: subA.tenantId,
      observed_at: new Date(Date.now() + 5000),
      metrics: { 'projects.max_projects': 4 },
      limit_gates: { 'projects.max_projects': ['pmo.enabled'] },
      source: 'gate-test',
    })
    await expect(assertCatalogCompatible(pool, lowered, 'lower-all-fresh-ok')).resolves.toBeUndefined()
  })

  it('allows publishing an unchanged catalog while active subscriptions name limits of their own above the catalog ceiling', async () => {
    // 1) Unchanged platform_v5.json (ai.assist.monthly:100) with a limit of its own of 200 and no usage snapshots.
    await seedActiveSubscription(await seedRelease(cloneBase()), ['crm'], { 'ai.assist.monthly': 200 })
    await expect(assertCatalogCompatible(pool, cloneBase(), 'unchanged-platform-v5')).resolves.toBeUndefined()

    // 2) A limit of its own (25) above the catalog ceiling (10) passes both when catalog ceiling is unchanged
    //    and when the catalog ceiling lowers to 5 (its own limit still governs the subscription).
    const capped = cloneBase()
    const projectsCapped = capped.tiers.find(t => t.id === 'projects')!
    projectsCapped.features = projectsCapped.features.map(f => f === 'limit:projects.max_projects' ? 'limit:projects.max_projects:10' : f)
    const cappedRelease = await seedRelease(capped)
    await seedActiveSubscription(cappedRelease, ['projects'], { 'projects.max_projects': 25 })

    await expect(assertCatalogCompatible(pool, capped, 'unchanged-capped-catalog')).resolves.toBeUndefined()

    const lowered = cloneBase()
    const projectsLowered = lowered.tiers.find(t => t.id === 'projects')!
    projectsLowered.features = projectsLowered.features.map(f => f === 'limit:projects.max_projects' ? 'limit:projects.max_projects:5' : f)
    await expect(assertCatalogCompatible(pool, lowered, 'lowered-but-own-limit')).resolves.toBeUndefined()
  })

  it('rejects a usage_snapshots row marked fresh when observed_at is 6 hours old (catalog_limit_below_usage)', async () => {
    const initial = cloneBase()
    const projectsInit = initial.tiers.find(t => t.id === 'projects')!
    projectsInit.features = projectsInit.features.map(f => f === 'limit:projects.max_projects' ? 'limit:projects.max_projects:10' : f)

    const release = await seedRelease(initial)
    const sub = await seedActiveSubscription(release, ['projects'])

    const now = new Date('2026-11-26T12:00:00.000Z')
    const sixHoursAgo = new Date(now.getTime() - 6 * 60 * 60 * 1000)
    await recordUsage(pool, {
      tenant_id: sub.tenantId,
      observed_at: sixHoursAgo,
      metrics: { 'projects.max_projects': 1 },
      limit_gates: { 'projects.max_projects': ['pmo.enabled'] },
      source: 'gate-test',
    })

    const lowered = cloneBase()
    const projectsLowered = lowered.tiers.find(t => t.id === 'projects')!
    projectsLowered.features = projectsLowered.features.map(f => f === 'limit:projects.max_projects' ? 'limit:projects.max_projects:5' : f)

    await expectCatalogGateError(
      () => assertCatalogCompatible(pool, lowered, 'lower-aged-fresh', now),
      'catalog_limit_below_usage',
      1,
    )

    // Once a snapshot within the 15-minute freshness window is recorded, the gate passes.
    await recordUsage(pool, {
      tenant_id: sub.tenantId,
      observed_at: new Date(now.getTime() - 5 * 60 * 1000),
      metrics: { 'projects.max_projects': 1 },
      limit_gates: { 'projects.max_projects': ['pmo.enabled'] },
      source: 'gate-test',
    })
    await expect(assertCatalogCompatible(pool, lowered, 'lower-recent-fresh', now)).resolves.toBeUndefined()
  })

  it('runs catalog-sync end-to-end: syncs fresh, is idempotent on repeat, and logs catalog.sync_failed on errors', async () => {
    const version = `sync-${randomUUID()}`

    // 1) Fresh catalog-sync against platform_v5.json.
    const first = await runCli(['catalog-sync', version, 'Initial catalog sync'])
    expect(first.stderr).toBe('')
    expect(first.code).toBe(0)
    const firstJson = JSON.parse(first.stdout.trim()) as {
      status: string
      version: string
      release_id: string
      pushed: number
      failed: number
    }
    expect(firstJson).toMatchObject({
      status: 'synced',
      version,
      pushed: 0,
      failed: 0,
    })
    expect(firstJson.release_id).toMatch(/^[0-9a-f-]{36}$/)

    const entryRow = (await pool.query('SELECT status, published_at, source_sha256 FROM catalog_entries WHERE version=$1', [version])).rows
    expect(entryRow).toHaveLength(1)
    expect(entryRow[0].status).toBe('published')
    expect(entryRow[0].published_at).toBeTruthy()
    expect(entryRow[0].source_sha256).toBe(platformV5Sha256)

    const releaseRow = (await pool.query('SELECT id, catalog_version FROM catalog_releases WHERE catalog_version=$1', [version])).rows
    expect(releaseRow).toHaveLength(1)
    expect(releaseRow[0].id).toBe(firstJson.release_id)

    // 2) Repeat catalog-sync with same version & bytes -> idempotent, status='already_synced', no duplicates.
    const second = await runCli(['catalog-sync', version, 'Repeat catalog sync'])
    expect(second.stderr).toBe('')
    expect(second.code).toBe(0)
    const secondJson = JSON.parse(second.stdout.trim()) as typeof firstJson
    expect(secondJson).toMatchObject({
      status: 'already_synced',
      version,
      release_id: firstJson.release_id,
      pushed: 0,
      failed: 0,
    })
    expect((await pool.query('SELECT count(*)::int AS n FROM catalog_entries WHERE version=$1', [version])).rows[0].n).toBe(1)
    expect((await pool.query('SELECT count(*)::int AS n FROM catalog_releases WHERE catalog_version=$1', [version])).rows[0].n).toBe(1)

    // 3a) Same version with different source bytes -> exits non-zero, writes catalog.sync_failed, leaves row unpublished.
    const mismatchVersion = `sync-mismatch-${randomUUID()}`
    await pool.query(
      "INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'draft','{}'::jsonb,$3)",
      [randomUUID(), mismatchVersion, 'f'.repeat(64)],
    )
    const mismatch = await runCli(['catalog-sync', mismatchVersion, 'Different bytes sync'])
    expect(mismatch.code).not.toBe(0)
    const mismatchAudit = (await pool.query(
      "SELECT action, subject, reason, metadata FROM audit_events WHERE action='catalog.sync_failed' AND subject=$1",
      [mismatchVersion],
    )).rows
    expect(mismatchAudit).toHaveLength(1)
    expect(mismatchAudit[0].metadata).toMatchObject({ code: 'catalog_source_mismatch' })
    expect((await pool.query('SELECT status, published_at FROM catalog_entries WHERE version=$1', [mismatchVersion])).rows[0]).toEqual({
      status: 'draft',
      published_at: null,
    })
    expect((await pool.query('SELECT count(*)::int AS n FROM catalog_releases WHERE catalog_version=$1', [mismatchVersion])).rows[0].n).toBe(0)

    // 3b) Failing repo check -> exits non-zero, writes catalog.sync_failed, publishes nothing.
    const checkFailVersion = `sync-check-fail-${randomUUID()}`
    const checkFail = await runCli(['catalog-sync', checkFailVersion, 'Broken python sync'], {
      LIWAN_CLI_PYTHON: '/nonexistent/python3',
    })
    expect(checkFail.code).not.toBe(0)
    const checkFailAudit = (await pool.query(
      "SELECT action, subject, metadata FROM audit_events WHERE action='catalog.sync_failed' AND subject=$1",
      [checkFailVersion],
    )).rows
    expect(checkFailAudit).toHaveLength(1)
    expect(checkFailAudit[0].metadata).toMatchObject({ code: 'catalog_invalid' })
    expect((await pool.query('SELECT count(*)::int AS n FROM catalog_entries WHERE version=$1', [checkFailVersion])).rows[0].n).toBe(0)
    expect((await pool.query('SELECT count(*)::int AS n FROM catalog_releases WHERE catalog_version=$1', [checkFailVersion])).rows[0].n).toBe(0)

    // 3c) Incompatible candidate (an issued agreement names an app absent from platform_v5.json)
    // refuses both `catalog-sync` (writing catalog.sync_failed) and `POST /v1/catalog/:id/publish` (returning 409).
    const extendedSolution = cloneBase()
    extendedSolution.tiers.push({
      id: 'fieldwork',
      name: 'Fieldwork',
      description: 'Extra application absent from platform_v5.json',
      sellable: true,
      modules: ['liwan_fieldwork'],
      features: ['boolean:fieldwork.enabled'],
    })
    const extRelease = await seedRelease(extendedSolution, `ext-${randomUUID()}`)
    const customer = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_login) VALUES($1,$2,$3)', [customer, 'Fieldwork customer', `${customer}@example.test`])
    await promise(customer, extRelease, ['fieldwork'])

    const incompatVersion = `sync-incompat-${randomUUID()}`
    const incompat = await runCli(['catalog-sync', incompatVersion, 'Incompatible candidate sync'])
    expect(incompat.code).not.toBe(0)
    const incompatAudit = (await pool.query(
      "SELECT action, subject, metadata FROM audit_events WHERE action='catalog.sync_failed' AND subject=$1",
      [incompatVersion],
    )).rows
    expect(incompatAudit).toHaveLength(1)
    expect(incompatAudit[0].metadata).toMatchObject({ code: 'catalog_app_in_use', affected_count: 1 })
    expect((await pool.query('SELECT count(*)::int AS n FROM catalog_entries WHERE version=$1', [incompatVersion])).rows[0].n).toBe(0)
    expect((await pool.query('SELECT count(*)::int AS n FROM catalog_releases WHERE catalog_version=$1', [incompatVersion])).rows[0].n).toBe(0)

    // Verify HTTP POST /v1/catalog/:id/publish enforces the exact same gate with 409 + affected_count.
    const validatedId = randomUUID()
    await pool.query(
      "INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'validated',$3,$4)",
      [validatedId, `http-incompat-${validatedId}`, baseSolution, platformV5Sha256],
    )
    const httpRefused = await httpPost(`/v1/catalog/${validatedId}/publish`, { reason: REASON })
    expect(httpRefused.status).toBe(409)
    expect(httpRefused.body).toMatchObject({ code: 'catalog_app_in_use', affected_count: 1 })
    expect((await pool.query('SELECT status, published_at FROM catalog_entries WHERE id=$1', [validatedId])).rows[0]).toEqual({
      status: 'validated',
      published_at: null,
    })
  }, 120_000)
})
