// Real PostgreSQL: `tenant-export`, `tenant-adopt` and `tenant-hosting` between two control databases of their own, `production` and
// `liwan`, whose catalogs hold the same solution under different release ids. Gated on CONTROL_TEST_DATABASE_URL.
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createHash, randomUUID } from 'node:crypto'
import { access, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Pool, type PoolClient } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { syncTenantStatus } from '../commercial/suspension.js'
import type { DeletionEffects } from '../commercial/tenant-deletion-effects.js'
import { buildDeletionPlan, planDigestOf } from '../commercial/tenant-deletion-plan.js'
import { runTenantDeletions } from '../commercial/tenant-deletion-run.js'
import type { Config } from '../config.js'
import { createPool, migrate, transaction } from '../db.js'
import { writeSourceStatus } from '../entitlements/lifecycle.js'
import { grantPermanentEntitlement } from '../entitlements/manual.js'
import { declareWriter, switchSource, type TenantSource } from '../entitlements/source.js'
import { insertRelease, markApplied } from '../entitlements/store.js'
import { moveVendorSuspension } from '../entitlements/vendor-suspension.js'
import { listBackupStatus } from '../shared/backup-status.js'
import { enqueueSharedJob } from '../shared/job-store.js'
import { hostOperatorActor, publishRegistryMutation, recoverRegistry } from '../shared/registry-store.js'
import { runSubscriptionReconfigure } from '../shared/subscription-reconfigure.js'
import { tenantDeletionActor } from '../shared/tenant-deletion-authority.js'
import { adoptTenant, changeHosting, exportLine, exportTenant, parseExport, type Hosting, type TenantExport } from '../shared/tenant-move.js'
import { client as vendorApi, setup, url } from './commercial-helpers.js'
import { runAdminCli } from './helpers/admin-cli.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { heldAt, waitsForLock } from './helpers/lock-race.js'
import { migrateBelow } from './helpers/migrations.js'
import { vendorAccount } from './helpers/vendor-session.js'

vi.setConfig({ testTimeout: 90_000 })

const who = { operator: 'cli:alice', reason: 'Move to its own host', dryRun: false }
const cliWho = ['--reason', who.reason, '--operator', 'alice']
const vendor = { issuer: vendorActorIssuer('tenant-move-test'), actorUid: 7 }
/** In every row of the workspace that must never leave this control plane. */
const SECRET = 'SECRET-MARKER'
const sha256 = (bytes: string | Buffer) => createHash('sha256').update(bytes).digest('hex')
const hex = () => randomUUID().replaceAll('-', '')

type Plane = { pool: Pool; runtimeUrl: string }
type Workspace = { id: string; slug: string; host: string; database: string }

const suite = url ? describe : describe.skip
suite('admin CLI tenant move (requires CONTROL_TEST_DATABASE_URL)', () => {
  const created: string[] = []
  let production: Plane, liwan: Plane
  let root = '', registry = '', runtimeConfig = ''

  const databaseUrl = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  async function onServer(sql: string) {
    const admin = new Pool({ connectionString: databaseUrl('postgres'), max: 1 })
    try { await admin.query(sql) } finally { await admin.end() }
  }
  async function newDatabase(label: string, template = 'template1'): Promise<string> {
    const name = `liwan_control_scratch_${label}${hex().slice(0, 8)}`
    await onServer(`CREATE DATABASE ${name} TEMPLATE ${template}`)
    created.push(name)
    return name
  }
  async function plane(label: string): Promise<Plane> {
    const name = await newDatabase(label)
    const pool = createPool(databaseUrl(name), { max: 6 })
    await migrate(pool, { allowEmptyDatabase: true })
    const { version } = await setup(pool)
    expect((await vendorApi(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Tenant move tests' })).status).toBe(201)
    await vendorAccount(pool, ['sales_manager', 'operations'], vendor.actorUid)
    return { pool, runtimeUrl: await roleUrl(url!, RUNTIME_ROLE, name) }
  }

  beforeAll(async () => {
    production = await plane('moveprod')
    liwan = await plane('moveliwan')
    root = await realpath(await mkdtemp(join(tmpdir(), 'liwan-tenant-move-')))
    const runtime = { schemaVersion: 1, projectName: 'liwan-shared-tenant-move', composeFile: join(root, 'compose.yml'), envFile: join(root, 'runtime.env'), stateDir: root, domainSuffix: 'move.test' }
    runtimeConfig = join(root, 'shared-runtime.json')
    await writeFile(runtime.composeFile, 'services: {}\n'); await writeFile(runtime.envFile, ''); await writeFile(runtimeConfig, JSON.stringify(runtime))
  })
  // Each test publishes into a file of its own.
  beforeEach(async () => { registry = join(await mkdtemp(join(root, 'registry-')), 'registry.json') })
  afterAll(async () => {
    await production?.pool.end(); await liwan?.pool.end()
    for (const name of created) await onServer(`DROP DATABASE ${name}`)
    if (root) await rm(root, { recursive: true, force: true })
  })

  const run = (on: Plane, args: string[], options: { stdin?: string; env?: Record<string, string | undefined> } = {}) => runAdminCli(args, { databaseUrl: on.runtimeUrl, installationId: 'cli-move-test', stdin: options.stdin,
    env: { LIWAN_TENANCY_MODE: 'shared', LIWAN_SHARED_RUNTIME_CONFIG: runtimeConfig, LIWAN_TENANT_REGISTRY_PATH: registry, ...options.env } })
  const published = async () => JSON.parse(await readFile(registry, 'utf8')) as { snapshotRevision: number; targets: Record<string, unknown>[] }
  const publishedTarget = async (w: Workspace) => (await published()).targets.find(target => target.tenantId === w.slug)
  /** Writes the registry file from the database, as a control plane that has been serving would have it. */
  const publish = (on: Plane) => recoverRegistry(on.pool, registry, hostOperatorActor(), 'Test registry')
  const exists = (path: string) => access(path).then(() => true, () => false)
  const noBarrier = async () => expect(await Promise.all([exists(`${registry}.pending`), exists(`${registry}.publisher-lock`)])).toEqual([false, false])

  /** Every row of every table, to prove that a command changed nothing. */
  async function dump(on: Plane) {
    const tables = (await on.pool.query("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")).rows.map(row => row.tablename as string)
    const rows: Record<string, string[]> = {}
    for (const table of tables) rows[table] = (await on.pool.query(`SELECT to_jsonb(t)::text AS row FROM "${table}" t ORDER BY 1`)).rows.map(row => row.row)
    return rows
  }
  async function unchangedBy(on: Plane, action: () => Promise<unknown>) {
    const file = await readFile(registry, 'utf8').catch(() => null)
    const before = await dump(on)
    await action()
    expect(await dump(on)).toEqual(before)
    expect(await readFile(registry, 'utf8').catch(() => null)).toBe(file)
    await noBarrier()
  }

  /** A workspace of the shared runtime as onboarding leaves it, bound and routed; `source` feeds it. */
  async function workspace(on: Plane, source: TenantSource = 'manual'): Promise<Workspace> {
    const id = randomUUID(), slug = `t${hex()}`, label = `w${hex().slice(0, 12)}`, host = `${label}.move.test`, database = `liwan_scratch_${hex()}`
    await on.pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,'مساحة ليوان','saas','shared_managed',$2,true,'active')", [id, `shared-${slug}`])
    await on.pool.query("INSERT INTO workspace_slugs(slug,state) VALUES($1,'active')", [label])
    await on.pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [id, slug, host, database])
    await on.pool.query('INSERT INTO shared_registry_hosts(host,control_tenant_id) VALUES($1,$2)', [host, id])
    await on.pool.query('UPDATE shared_registry_state SET revision=revision+1')
    await transaction(on.pool, async client => {
      await declareWriter(client, source)
      await client.query('INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,$2)', [id, source])
    })
    return { id, slug, host, database }
  }
  const grant = (on: Plane, w: Workspace, apps: string[] = ['crm', 'people']) => grantPermanentEntitlement(on.pool, { tenantId: w.id, apps, replaces: undefined, actor: 'cli:alice', reason: 'Own workspace', dryRun: false })
  const latestJob = async (on: Plane, w: Workspace) => (await on.pool.query("SELECT id,state,payload FROM shared_jobs WHERE control_tenant_id=$1 ORDER BY created_at DESC,id DESC LIMIT 1", [w.id])).rows[0]
  async function deliver(on: Plane, w: Workspace) {
    const result = await runSubscriptionReconfigure(on.pool, (await latestJob(on, w)).id, async ({ job }: { job: SharedReconfigureJob }) => ({
      order_id: job.authority.order_id, tenant_id: job.binding.database, database: job.binding.database, target_revision_id: job.authority.target_revision_id,
      observed_entitlement_digest: job.authority.entitlement.digest, observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1 }))
    expect(result).toMatchObject({ state: 'verified' })
  }
  const vendorMove = (on: Plane, w: Workspace, move: 'suspend' | 'resume') => moveVendorSuspension(on.pool, { tenant_id: w.id, move, reason: 'Move window', actor: 'cli:alice' })
  /** Pushes every waiting status to a stub workspace and returns what the stub was told about this one. */
  async function pushStatus(on: Plane, w: Workspace) {
    const told: unknown[] = []
    await syncTenantStatus(on.pool, { limit: 100, runner: async ({ tenant_id, status, suspension_reason }) => { if (tenant_id === w.id) told.push({ status, suspension_reason }) } })
    return told
  }
  /** A workspace that may leave: fed by the team, its grant applied, its vendor suspension confirmed, nothing in flight. */
  async function movable(on: Plane = production): Promise<Workspace> {
    const w = await workspace(on)
    await grant(on, w)
    await deliver(on, w)
    await vendorMove(on, w, 'suspend')
    expect(await pushStatus(on, w)).toEqual([{ status: 'suspended', suspension_reason: 'vendor' }])
    return w
  }
  async function customerOf(on: Plane, w: Workspace) {
    const customer = randomUUID()
    await on.pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, `${SECRET} customer`, w.id, `${SECRET} admin`, `${SECRET}-${customer}@example.test`])
    return customer
  }
  const insertJob = (on: Plane, w: Workspace, state: string, authority: Record<string, unknown> = {}) => on.pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state)
    VALUES($1,$2,$3,$4,repeat('a',64),'test',1,'In flight',$5) RETURNING id`, [randomUUID(), w.id, randomUUID(), { operation: 'reconfigure', authority }, state])
  /** A restore approved for the workspace into `target`; returns the approval. */
  async function approvedRestore(on: Plane, w: Workspace, target = `liwan_scratch_${hex()}`) {
    const backup = randomUUID(), approval = randomUUID()
    await on.pool.query("INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by) VALUES($1,$2,$3,$4,$4,'{}',$5,$5,'fixture','verified','test')", [backup, w.id, w.slug, w.database, 'a'.repeat(64)])
    await on.pool.query("INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at) VALUES($1,$2,$3,$4,'Approved restore',now()+interval '1 hour')", [approval, backup, w.id, target])
    return approval
  }

  const binding = async (on: Plane, w: Workspace) => (await on.pool.query('SELECT control_tenant_id,tenant_id,host,database_name,filestore,enabled,retired,registry_revision::int FROM shared_registry_bindings WHERE control_tenant_id=$1', [w.id])).rows[0]
  const hosting = async (on: Plane, w: Workspace) => (await on.pool.query('SELECT hosting_model FROM tenants WHERE id=$1', [w.id])).rows[0].hosting_model
  const state = async (on: Plane, w: Workspace) => (await on.pool.query('SELECT source,status,suspension_reason,status_pushed,suspension_reason_pushed,coverage_revision,applied_release_id FROM entitlement_state WHERE control_tenant_id=$1', [w.id])).rows[0]
  const move = (on: Plane, w: Workspace, to: Hosting, over: Partial<typeof who> = {}) => changeHosting(on.pool, registry, { ...who, ...over, tenantId: w.id, to })
  const adopt = (exported: TenantExport, over: Partial<typeof who> & { sha256?: string } = {}) => adoptTenant(liwan.pool, registry, { ...who, sha256: sha256(`${exportLine(exported)}\n`), ...over, exported })

  // Each case breaks one condition of a workspace that may otherwise leave. The export and the hand-over refuse it alike.
  const REFUSED: [string, string, (w: Workspace) => Promise<unknown>][] = [
    ['tenant_hosted_elsewhere', 'the customer hosts it', w => production.pool.query("UPDATE tenants SET hosting_model='customer_hosted' WHERE id=$1", [w.id])],
    ['tenant_not_active', 'it needs intervention', w => production.pool.query("UPDATE tenants SET status='needs_intervention' WHERE id=$1", [w.id])],
    ['tenant_not_active', 'it is not a SaaS workspace', w => production.pool.query("UPDATE tenants SET commercial_mode='non_saas' WHERE id=$1", [w.id])],
    ['tenant_operations_unavailable', 'its operations are off', w => production.pool.query('UPDATE tenants SET operations_enabled=false WHERE id=$1', [w.id])],
    ['tenant_binding_unavailable', 'its route is disabled', w => production.pool.query('UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [w.id])],
    ['workspace_deletion_open', 'its deletion is requested', async w => production.pool.query("INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by) VALUES($1,$2,'requested',now(),'t')", [randomUUID(), await customerOf(production, w)])],
    ['tenant_source_not_manual', 'the Liwan instance feeds it', w => transaction(production.pool, client => switchSource(client, { tenantId: w.id, to: 'billing_source', actor: 'cli:alice', reason: 'Another source' }))],
    ['tenant_release_not_applied', 'its applied release was withdrawn', w => production.pool.query('UPDATE entitlement_releases SET authorized=false WHERE control_tenant_id=$1', [w.id])],
    ['tenant_release_not_applied', 'a newer grant waits for its delivery', w => grant(production, w, ['crm'])],
    ['tenant_suspension_unconfirmed', 'it was resumed', w => vendorMove(production, w, 'resume')],
    ['tenant_suspension_unconfirmed', 'the workspace has not confirmed the suspension', w => production.pool.query('UPDATE entitlement_state SET status_pushed=NULL WHERE control_tenant_id=$1', [w.id])],
    ['tenant_suspension_unconfirmed', 'the workspace confirmed another reason', w => production.pool.query("UPDATE entitlement_state SET suspension_reason_pushed='non_payment' WHERE control_tenant_id=$1", [w.id])],
    ['tenant_job_open', 'a job is queued', w => insertJob(production, w, 'queued')],
    ['tenant_job_open', 'a job is running', async w => {
      const inserted = await insertJob(production, w, 'running')
      const id: string = inserted.rows[0]!.id
      // No worker owns this fabricated actor; retire its exact row after the refusal assertions.
      return async () => { await production.pool.query("UPDATE shared_jobs SET state='failed' WHERE id=$1 AND state='running'", [id]) }
    }],
    ['tenant_job_open', 'an AI push needs intervention', w => insertJob(production, w, 'needs_intervention', { ai_push: true })],
    ['tenant_job_open', 'a restored copy waits for its route', async w => production.pool.query("INSERT INTO shared_restore_publications(approval_id,control_tenant_id,runtime_scope,issuer,actor_uid,reason) VALUES($1,$2,'scope','test',7,'Publish the copy')", [await approvedRestore(production, w), w.id])],
    ['tenant_job_open', 'a storage run is due', w => production.pool.query('INSERT INTO tenant_storage(control_tenant_id) VALUES($1)', [w.id])],
  ]

  describe('tenant-export', () => {
    it.each(REFUSED)('refuses with %s when %s, and so does the hand-over; neither changes anything', async (code, _why, breakIt) => {
      const w = await movable()
      const cleanup = await breakIt(w)
      try {
        await publish(production)
        await unchangedBy(production, async () => {
          await expect(exportTenant(production.pool, w.id)).rejects.toMatchObject({ code })
          // A disabled route of a shared workspace is no state the hand-over knows, so it is named for what it is; so is a customer's own host.
          const inconsistent = ['tenant_binding_unavailable', 'tenant_hosted_elsewhere'].includes(code)
          await expect(move(production, w, 'dedicated')).rejects.toMatchObject({ code: inconsistent ? 'tenant_hosting_inconsistent' : code })
        })
      } finally {
        if (typeof cleanup === 'function') await cleanup()
      }
    })

    it('refuses an unknown tenant, one without a binding, one suspended for non-payment and one still on a billing release', async () => {
      const unbound = randomUUID()
      await production.pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,'Unbound','saas','shared_managed',$2,true,'active')", [unbound, `move-${unbound}`])
      const unpaid = await workspace(production)
      await grant(production, unpaid); await deliver(production, unpaid)
      await transaction(production.pool, client => writeSourceStatus(client, 'manual', unpaid.id, { status: 'suspended', reason: 'non_payment' }))
      await pushStatus(production, unpaid)
      const billed = await workspace(production, 'billing'), release = randomUUID()
      await transaction(production.pool, async client => {
        await insertRelease(client, { id: release, tenantId: billed.id, source: 'billing', revisionId: randomUUID(), entitlement: { modules: ['liwan_core'], features: { 'users.limit': 3 }, digest: 'a'.repeat(64), compiler_version: '1' } })
        await markApplied(client, release)
        await switchSource(client, { tenantId: billed.id, to: 'manual', actor: 'cli:alice', reason: 'By hand from now on' })
      })
      await vendorMove(production, billed, 'suspend'); await pushStatus(production, billed)
      for (const [id, code] of [[randomUUID(), 'tenant_not_found'], [unbound, 'tenant_binding_unavailable'], [unpaid.id, 'tenant_suspension_unconfirmed'], [billed.id, 'tenant_release_not_applied']] as const) {
        await expect(exportTenant(production.pool, id), code).rejects.toMatchObject({ code })
      }
    })

    it('refuses while a status push holds the workspace, and so does the hand-over', async () => {
      const w = await movable()
      await publish(production)
      const pushing: PoolClient = await production.pool.connect()
      try {
        await pushing.query('SELECT pg_advisory_lock(hashtextextended($1,0))', [`tenant-status:${w.id}`])
        await expect(exportTenant(production.pool, w.id)).rejects.toMatchObject({ code: 'tenant_status_push_running' })
        await expect(move(production, w, 'dedicated')).rejects.toMatchObject({ code: 'tenant_status_push_running' })
        await noBarrier()
      } finally {
        await pushing.query('SELECT pg_advisory_unlock_all()')
        pushing.release()
      }
      await expect(exportTenant(production.pool, w.id)).resolves.toMatchObject({ tenant: { id: w.id } })
    })

    it('prints exactly the export, the same bytes each time, without a customer, administrator, storage answer or token, and writes nothing', async () => {
      const w = await movable()
      const customer = await customerOf(production, w)
      await production.pool.query("INSERT INTO tenant_storage(control_tenant_id,state,stage,next_run_at,response) VALUES($1,'active','verified',NULL,$2)", [w.id, { bucket: `${SECRET}-bucket` }])
      await production.pool.query("INSERT INTO billing_source_subscriptions(subscription_id,revision,snapshot,origin,control_tenant_id,bound_at) VALUES($1,1,$2,'event',$3,now())",
        [Math.floor(Math.random() * 1e12) + 1, { status: 'active', portal_url: `https://liwan.test/my?token=${SECRET}` }, w.id])
      let line = ''
      await unchangedBy(production, async () => {
        const first = await run(production, ['tenant-export', w.id]), second = await run(production, ['tenant-export', w.id])
        expect(first.stderr).toBe(''); expect(first.code).toBe(0)
        expect(second.stdout).toBe(first.stdout)
        line = first.stdout
      })
      const release = (await production.pool.query('SELECT id,revision_id,entitlement FROM entitlement_releases WHERE control_tenant_id=$1', [w.id])).rows[0]
      expect(JSON.parse(line)).toEqual({
        format: 'liwan-tenant-move', version: 1,
        tenant: { id: w.id, name: 'مساحة ليوان' },
        binding: { tenant_id: w.slug, host: w.host, database: w.database },
        release: { id: release.id, revision_id: release.revision_id, entitlement: release.entitlement },
        coverage_revision: 1,
      })
      expect(Object.keys(release.entitlement).sort()).toEqual(['compiler_version', 'digest', 'features', 'modules'])
      expect(line.endsWith('\n')).toBe(true); expect(line.trim()).not.toContain('\n')
      for (const secret of [SECRET, customer, 'portal', 'bucket']) expect(line).not.toContain(secret)
    })

    it('takes the tenant id alone', async () => {
      for (const args of [[], ['x', 'y'], [randomUUID(), ...cliWho]]) {
        const result = await run(production, ['tenant-export', ...args])
        expect(result).toMatchObject({ code: 1, stdout: '', stderr: 'tenant-export takes exactly one argument: the tenant id\n' })
      }
    })
  })

  describe('tenant-adopt', () => {
    it('records the workspace row by row, publishes it, and changes nothing the second time, also after it was resumed', async () => {
      const w = await movable()
      const line = (await run(production, ['tenant-export', w.id])).stdout
      const command = ['tenant-adopt', w.id, '--sha256', sha256(line), ...cliWho]

      await unchangedBy(liwan, async () => {
        expect(await run(liwan, [...command, '--dry-run'], { stdin: line })).toEqual({ code: 0, stderr: '', stdout: `dry run: would adopt tenant ${w.id}\n` })
      })
      expect(await run(liwan, command, { stdin: line })).toEqual({ code: 0, stderr: '', stdout: `adopted tenant ${w.id}, suspended\n` })

      const exported = JSON.parse(line) as TenantExport
      const one = async (sql: string) => (await liwan.pool.query(sql, [w.id])).rows
      const [tenant] = await one('SELECT * FROM tenants WHERE id=$1')
      expect(tenant).toMatchObject({ name: 'مساحة ليوان', commercial_mode: 'saas', hosting_model: 'shared_managed', status: 'active', operations_enabled: true, inventory_target: `shared-${w.slug}`,
        catalog_version: null, catalog_tier: null, desired_policy: null, observed_policy: null, policy_revision: null, health_checked_at: null })
      expect(await binding(liwan, w)).toEqual({ control_tenant_id: w.id, tenant_id: w.slug, host: w.host, database_name: w.database, filestore: w.database, enabled: true, retired: false, registry_revision: 1 })
      expect(await one('SELECT host FROM shared_registry_hosts WHERE control_tenant_id=$1')).toEqual([{ host: w.host }])
      expect((await liwan.pool.query('SELECT customer_id,state FROM workspace_slugs WHERE slug=$1', [w.host.split('.')[0]])).rows).toEqual([{ customer_id: null, state: 'active' }])
      expect(await state(liwan, w)).toEqual({ source: 'manual', status: 'suspended', suspension_reason: 'vendor', status_pushed: 'suspended', suspension_reason_pushed: 'vendor', coverage_revision: 1, applied_release_id: exported.release.id })
      const releases = await one('SELECT id,source,revision_id,entitlement,authorized,applied_at FROM entitlement_releases WHERE control_tenant_id=$1')
      expect(releases).toEqual([{ ...exported.release, source: 'manual', authorized: true, applied_at: expect.any(Date) }])
      const target = { host: w.host, tenantId: w.slug, database: w.database, filestore: w.database, enabled: true, retired: false, registryRevision: 1 }
      const file = await published()
      expect(file.targets).toEqual([target])
      expect(await one('SELECT snapshot_revision::int,actor_uid::int,issuer,reason,before_target,after_target FROM shared_registry_audit WHERE control_tenant_id=$1'))
        .toEqual([{ snapshot_revision: file.snapshotRevision, actor_uid: 0, issuer: 'operator', reason: who.reason, before_target: null, after_target: target }])
      expect(await one('SELECT actor,action,reason,metadata FROM audit_events WHERE subject=$1::text')).toEqual([{ actor: 'cli:alice', action: 'tenant.adopted', reason: who.reason, metadata: { export_sha256: sha256(line) } }])
      for (const table of ['customers', 'shared_onboardings', 'shared_jobs', 'tenant_storage', 'entitlement_source_switches']) expect((await liwan.pool.query(`SELECT 1 FROM ${table}`)).rowCount, table).toBe(0)
      await noBarrier()

      const again = () => unchangedBy(liwan, async () => {
        expect(await run(liwan, command, { stdin: line })).toEqual({ code: 0, stderr: '', stdout: `already adopted: tenant ${w.id}\n` })
      })
      await again()
      expect(await pushStatus(liwan, w)).toEqual([])
      expect(await vendorMove(liwan, w, 'resume')).toMatchObject({ result: 'changed', source: 'manual' })
      expect(await pushStatus(liwan, w)).toEqual([{ status: 'active', suspension_reason: null }])
      await again()
      const other = `${line.trimEnd()} \n`
      expect(await run(liwan, ['tenant-adopt', w.id, '--sha256', sha256(other), ...cliWho], { stdin: other })).toMatchObject({ code: 1, stderr: 'tenant_adopted_from_another_export\n' })

      // The restored workspace runs the exported grant: the same one is granted already here, whatever this database calls its catalog release.
      expect(await grant(liwan, w)).toEqual({ outcome: 'already_granted', digest: exported.release.entitlement.digest })
      expect((await latestJob(liwan, w))).toBeUndefined()
      expect(await grant(liwan, w, ['crm'])).toMatchObject({ outcome: 'granted' })
      expect((await latestJob(liwan, w)).payload.authority).toMatchObject({ previous_revision_id: exported.release.revision_id, commercial_valid_until_revision: 2 })
      await deliver(liwan, w)
      expect((await state(liwan, w)).coverage_revision).toBe(2)
    })

    it('asks for registry-recover while the published file does not hold the workspace yet', async () => {
      const w = await movable(), exported = await exportTenant(production.pool, w.id)
      expect(await adopt(exported)).toBe('moved')
      await writeFile(registry, JSON.stringify({ schemaVersion: 1, snapshotRevision: 0, targets: [] }))
      await expect(adopt(exported)).rejects.toMatchObject({ code: 'registry_publication_incomplete' })
      await publish(liwan)
      expect(await adopt(exported)).toBe('unchanged')
    })

    it.each<[string, string, (exported: TenantExport, other: Workspace) => Promise<unknown>]>([
      ['tenant_id_taken', 'a tenant of that id was not adopted', ({ tenant }) => liwan.pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Other','saas','shared_managed',$2,true)", [tenant.id, `other-${tenant.id}`])],
      ['tenant_binding_taken', 'the host label is taken', ({ binding: b }) => liwan.pool.query("INSERT INTO workspace_slugs(slug,state,retired_at) VALUES($1,'retired',now())", [b.host.split('.')[0]])],
      ['tenant_binding_taken', 'another workspace once had the host', ({ binding: b }, other) => liwan.pool.query('INSERT INTO shared_registry_hosts(host,control_tenant_id) VALUES($1,$2)', [b.host, other.id])],
      ['tenant_binding_taken', 'another workspace has the database', ({ binding: b }) => bindOther({ database: b.database })],
      ['tenant_binding_taken', 'another workspace has the slug', ({ binding: b }) => bindOther({ slug: b.tenant_id })],
      ['tenant_binding_taken', 'an onboarding holds the host', ({ binding: b }, other) => liwan.pool.query("INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name) VALUES($1,$1,'test',7,$2,'A','a@b.test',$3,$4,$5)", [other.id, 'a'.repeat(64), b.host, other.slug, other.database])],
      ['tenant_binding_taken', 'a restore holds the database', ({ binding: b }, other) => approvedRestore(liwan, other, b.database)],
      ['release_id_taken', 'another workspace has the release id', ({ release }, other) => transaction(liwan.pool, async client => { await declareWriter(client, 'manual'); await insertRelease(client, { id: release.id, tenantId: other.id, source: 'manual', revisionId: randomUUID(), entitlement: release.entitlement }) })],
    ])('refuses with %s when %s, writing nothing', async (code, _why, take) => {
      const exported = await exportTenant(production.pool, (await movable()).id)
      await take(exported, await workspace(liwan))
      await unchangedBy(liwan, () => expect(adopt(exported)).rejects.toMatchObject({ code }))
    })
    async function bindOther(over: { slug?: string; database?: string }) {
      const id = randomUUID(), slug = over.slug ?? `t${hex()}`, database = over.database ?? `liwan_scratch_${hex()}`
      await liwan.pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Other','saas','shared_managed',$2,true)", [id, `other-${id}`])
      await liwan.pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [id, slug, `${id}.other.test`, database])
    }

    it('refuses a file that is not the export it is said to be, before it touches the database', async () => {
      const w = await movable(), exported = await exportTenant(production.pool, w.id), line = `${exportLine(exported)}\n`
      const refuse = (text: string | Buffer, digest = sha256(text)) => { try { parseExport(typeof text === 'string' ? Buffer.from(text) : text, digest) } catch (error) { return (error as { code: string }).code } return 'accepted' }
      expect(refuse(line)).toBe('accepted')
      expect(refuse(line.replace(w.host, `x${w.host}`), sha256(line))).toBe('export_digest_mismatch')
      expect(refuse(line.trimEnd(), sha256(line))).toBe('export_digest_mismatch')
      const altered = (change: (value: any) => void) => { const value = structuredClone(exported); change(value); return JSON.stringify(value) }
      for (const [name, text] of Object.entries<string | Buffer>({
        'not JSON': '{', 'empty': '', 'not UTF-8': Buffer.from([0x22, 0xff, 0x22]),
        'another format': altered(v => { v.format = 'other' }), 'another version': altered(v => { v.version = 2 }), 'an extra key': altered(v => { v.customer = 'x' }), 'an extra nested key': altered(v => { v.binding.enabled = true }),
        'a missing revision': altered(v => { delete v.release.revision_id }), 'a negative coverage': altered(v => { v.coverage_revision = -1 }), 'a coverage beyond the column': altered(v => { v.coverage_revision = 2 ** 31 }),
        'a development database': altered(v => { v.binding.database = 'liwan_dev' }), 'a malformed host': altered(v => { v.binding.host = 'Host' }), 'an empty name': altered(v => { v.tenant.name = '' }),
        'an entitlement without a digest': altered(v => { delete v.release.entitlement.digest }),
      })) expect(refuse(text), name).toBe('export_invalid')

      await unchangedBy(liwan, async () => {
        const adoptCli = (id: string, digest: string, stdin: string, env = {}) => run(liwan, ['tenant-adopt', id, '--sha256', digest, ...cliWho], { stdin, env })
        expect(await adoptCli(randomUUID(), sha256(line), line)).toMatchObject({ code: 1, stdout: '', stderr: 'export_tenant_mismatch\n' })
        expect(await adoptCli(w.id, 'a'.repeat(64), line)).toMatchObject({ code: 1, stdout: '', stderr: 'export_digest_mismatch\n' })
        const oversized = ' '.repeat(1024 * 1024) + line
        expect(await adoptCli(w.id, sha256(oversized), oversized)).toMatchObject({ code: 1, stdout: '', stderr: 'export_invalid\n' })
        expect(await adoptCli(w.id, 'short', line)).toMatchObject({ code: 1, stdout: '', stderr: '--sha256 <64 hex characters> required\n' })
        expect(await adoptCli(w.id, sha256(line), line, { LIWAN_SHARED_RUNTIME_CONFIG: undefined })).toMatchObject({ code: 1, stdout: '', stderr: 'shared_adapter_unavailable\n' })
      })
    })
  })

  describe('tenant-hosting', () => {
    it('hands a workspace over and takes it back exactly, each once, with its two audit rows', async () => {
      const w = await movable(), stays = await workspace(production)
      await publish(production)
      const exported = `${exportLine(await exportTenant(production.pool, w.id))}\n`
      const everything = async () => ({ tenant: (await production.pool.query('SELECT * FROM tenants WHERE id=$1', [w.id])).rows, state: await state(production, w), releases: (await production.pool.query('SELECT * FROM entitlement_releases WHERE control_tenant_id=$1', [w.id])).rows,
        binding: { ...await binding(production, w), registry_revision: null }, target: { ...await publishedTarget(w), registryRevision: null } })
      const before = await everything(), revision = (await published()).snapshotRevision
      const keepClosed = 'reminder: CONNECT on the old database must be revoked from the runtime roles; never drop that database because of database_unbound\n'
      const openAgain = 'reminder: the runtime roles need CONNECT on the database again before you resume the tenant\n'
      const hostingCli = (to: string, ...rest: string[]) => run(production, ['tenant-hosting', w.id, '--to', to, ...cliWho, ...rest])

      await unchangedBy(production, async () => {
        expect(await hostingCli('dedicated', '--dry-run')).toEqual({ code: 0, stderr: '', stdout: `dry run: tenant ${w.id} would be hosted elsewhere\n${keepClosed}` })
        expect(await hostingCli('shared')).toEqual({ code: 0, stderr: '', stdout: `already hosted here: tenant ${w.id}\n` })
      })
      expect(await hostingCli('dedicated')).toEqual({ code: 0, stderr: '', stdout: `tenant ${w.id} is now hosted elsewhere\n${keepClosed}` })
      expect(await hosting(production, w)).toBe('dedicated_managed')
      expect(await binding(production, w)).toMatchObject({ enabled: false, retired: false, registry_revision: 2 })
      expect((await published()).snapshotRevision).toBe(revision + 1)
      expect(await publishedTarget(w)).toBeUndefined()
      expect(await publishedTarget(stays)).toMatchObject({ enabled: true })
      await noBarrier()

      await unchangedBy(production, async () => {
        expect(await hostingCli('dedicated')).toEqual({ code: 0, stderr: '', stdout: `already hosted elsewhere: tenant ${w.id}\n` })
        expect(await hostingCli('shared', '--dry-run')).toEqual({ code: 0, stderr: '', stdout: `dry run: tenant ${w.id} would be hosted here\n${openAgain}` })
        await expect(exportTenant(production.pool, w.id)).rejects.toMatchObject({ code: 'tenant_hosted_elsewhere' })
      })
      expect(await hostingCli('shared')).toEqual({ code: 0, stderr: '', stdout: `tenant ${w.id} is now hosted here\n${openAgain}` })
      expect(await everything()).toEqual(before)
      expect(await binding(production, w)).toMatchObject({ enabled: true, registry_revision: 3 })
      expect((await production.pool.query("SELECT actor,reason,metadata FROM audit_events WHERE subject=$1 AND action='tenant.hosting_changed' ORDER BY created_at", [w.id])).rows).toEqual([
        { actor: 'cli:alice', reason: who.reason, metadata: { from: 'shared', to: 'dedicated', export_sha256: sha256(exported) } },
        { actor: 'cli:alice', reason: who.reason, metadata: { from: 'dedicated', to: 'shared' } },
      ])
      expect((await production.pool.query("SELECT issuer,actor_uid::int,before_target->>'enabled' AS was,after_target->>'enabled' AS is FROM shared_registry_audit WHERE control_tenant_id=$1 ORDER BY snapshot_revision", [w.id])).rows)
        .toEqual([{ issuer: 'operator', actor_uid: 0, was: 'true', is: 'false' }, { issuer: 'operator', actor_uid: 0, was: 'false', is: 'true' }])
      // Back here it works as before: resumed, it is told so.
      await vendorMove(production, w, 'resume')
      expect(await pushStatus(production, w)).toEqual([{ status: 'active', suspension_reason: null }])
    })

    it.each<[string, string, (w: Workspace) => Promise<unknown>]>([
      ['workspace_deletion_open', 'its deletion is requested', async w => production.pool.query("INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by) VALUES($1,$2,'requested',now(),'t')", [randomUUID(), await customerOf(production, w)])],
      // No writer switches the source of a workspace hosted elsewhere, so the row is written past them.
      ['tenant_source_not_manual', 'another source feeds it', w => transaction(production.pool, async client => { await declareWriter(client, 'switch'); await client.query("UPDATE entitlement_state SET source='billing_source' WHERE control_tenant_id=$1", [w.id]) })],
      ['tenant_suspension_unconfirmed', 'its suspension is not confirmed', w => production.pool.query('UPDATE entitlement_state SET status_pushed=NULL WHERE control_tenant_id=$1', [w.id])],
      ['tenant_hosting_inconsistent', 'its route is enabled', w => production.pool.query('UPDATE shared_registry_bindings SET enabled=true,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [w.id])],
      ['tenant_hosting_inconsistent', 'the customer hosts it', w => production.pool.query("UPDATE tenants SET hosting_model='customer_hosted' WHERE id=$1", [w.id])],
    ])('does not take it back with %s when %s', async (code, _why, breakIt) => {
      const w = await movable()
      await workspace(production)
      await move(production, w, 'dedicated')
      await breakIt(w)
      await unchangedBy(production, () => expect(move(production, w, 'shared')).rejects.toMatchObject({ code }))
    })

    it('refuses an unknown tenant, one without a binding and a wrong or missing option', async () => {
      const unbound = randomUUID()
      await production.pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,'Unbound','saas','dedicated_managed',$2,true,'active')", [unbound, `move-${unbound}`])
      for (const to of ['dedicated', 'shared'] as const) {
        await expect(changeHosting(production.pool, registry, { ...who, tenantId: randomUUID(), to })).rejects.toMatchObject({ code: 'tenant_not_found' })
        await expect(changeHosting(production.pool, registry, { ...who, tenantId: unbound, to })).rejects.toMatchObject({ code: 'tenant_binding_unavailable' })
      }
      for (const args of [[], ['--to', 'elsewhere']]) expect(await run(production, ['tenant-hosting', unbound, ...args, ...cliWho])).toMatchObject({ code: 1, stdout: '', stderr: '--to dedicated|shared required\n' })
      expect(await run(production, ['tenant-hosting', unbound, '--to', 'dedicated', ...cliWho], { env: { LIWAN_TENANT_REGISTRY_PATH: undefined } }))
        .toMatchObject({ code: 1, stdout: '', stderr: 'registry_unavailable: LIWAN_TENANT_REGISTRY_PATH is not configured\n' })
    })

    it('leaves no change and no barrier when a write fails', async () => {
      const w = await movable()
      await workspace(production)
      await publish(production)
      await production.pool.query("CREATE FUNCTION move_test_refuse() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'forced_failure'; END $$")
      await production.pool.query('CREATE TRIGGER move_test_refuse BEFORE INSERT ON shared_registry_audit FOR EACH ROW EXECUTE FUNCTION move_test_refuse()')
      try { await unchangedBy(production, () => expect(move(production, w, 'dedicated')).rejects.toThrow('forced_failure')) }
      finally { await production.pool.query('DROP FUNCTION move_test_refuse CASCADE') }
      expect(await move(production, w, 'dedicated')).toBe('moved')
    })

    it('refuses to hand over the only workspace of the registry, on a dry run too', async () => {
      const w = await movable()
      const others = (await production.pool.query("UPDATE tenants SET hosting_model='dedicated_managed' WHERE hosting_model='shared_managed' AND id<>$1 RETURNING id", [w.id])).rows.map(row => row.id)
      try {
        await publish(production)
        expect((await published()).targets).toHaveLength(1)
        await unchangedBy(production, async () => { for (const dryRun of [false, true]) await expect(move(production, w, 'dedicated', { dryRun })).rejects.toMatchObject({ code: 'registry_would_be_empty' }) })
      } finally { await production.pool.query("UPDATE tenants SET hosting_model='shared_managed' WHERE id=ANY($1)", [others]) }
    })

    it.each<[string, (w: Workspace) => Promise<unknown>]>([
      ['resume', w => vendorMove(production, w, 'resume')],
      ['suspend', w => vendorMove(production, w, 'suspend')],
      ['switch of source', w => transaction(production.pool, client => switchSource(client, { tenantId: w.id, to: 'billing_source', actor: 'cli:bob', reason: 'Another source' }))],
    ])('refuses a %s that started before the hand-over committed, and leaves the entitlement as the hand-over left it', async (_name, command) => {
      const w = await movable()
      await workspace(production)
      const before = await state(production, w)
      const { held, reached, release } = heldAt(production.pool, 'COMMIT')
      const handOver = changeHosting(held, registry, { ...who, tenantId: w.id, to: 'dedicated' })
      let late: Promise<unknown>
      try {
        await Promise.race([reached, handOver])
        // The hand-over is not committed: whatever the command reads first is a shared workspace, then it waits for the state row the hand-over holds.
        late = command(w).then(outcome => outcome, error => error)
        await waitsForLock(production.pool, 'SELECT source,status')
        expect(await hosting(production, w)).toBe('shared_managed')
      } finally { release() }
      expect(await handOver).toBe('moved')
      expect(await late).toMatchObject({ message: 'tenant_hosted_elsewhere' })
      expect(await state(production, w)).toEqual(before)
      expect((await production.pool.query("SELECT action FROM audit_events WHERE subject=$1 ORDER BY created_at", [w.id])).rows.map(row => row.action)).toEqual(['entitlement.manual_granted', 'tenant.vendor_suspended', 'tenant.hosting_changed'])
      // Nothing is stuck: the workspace can still be taken back.
      expect(await move(production, w, 'shared')).toBe('moved')
    })

    it('waits for a storage request that is being written and refuses the hand-over it makes due', async () => {
      const w = await movable()
      await workspace(production)
      await production.pool.query("INSERT INTO tenant_storage(control_tenant_id,state,stage,next_run_at) VALUES($1,'active','verified',NULL)", [w.id])
      const asking = await production.pool.connect()
      try {
        await asking.query('BEGIN')
        await asking.query("UPDATE tenant_storage SET operation='rotate',next_run_at=clock_timestamp() WHERE control_tenant_id=$1", [w.id])
        const handOver = move(production, w, 'dedicated').then(outcome => outcome, error => error)
        await waitsForLock(production.pool, 'SELECT 1 FROM tenant_storage')
        await asking.query('COMMIT')
        expect(await handOver).toMatchObject({ code: 'tenant_job_open' })
      } finally { asking.release() }
      expect(await hosting(production, w)).toBe('shared_managed')
      await noBarrier()
    })

    it('stops every production path for a workspace handed over: suspend, resume, grant, job, registry mutation and deletion; the backup list leaves it out', async () => {
      const w = await movable(), customer = await customerOf(production, w)
      await workspace(production)
      const listed = async () => {
        const ids: string[] = []
        for (let page = 1; ; page++) {
          const { items, total } = await listBackupStatus(production.pool, { page, includeControl: false })
          ids.push(...items.map(item => item.tenant_id))
          if (!items.length) return { ids, total }
        }
      }
      const before = await listed()
      expect(before.ids).toContain(w.id)
      await move(production, w, 'dedicated')
      const after = await listed()
      expect(after.ids).toEqual(before.ids.filter(id => id !== w.id))
      expect(after.total).toBe(before.total - 1)

      for (const command of ['suspend', 'resume'] as const) await expect(vendorMove(production, w, command)).rejects.toMatchObject({ code: 'tenant_hosted_elsewhere' })
      await expect(grant(production, w, ['crm'])).rejects.toThrow('no enabled workspace binding')
      await expect(enqueueSharedJob(production.pool, w.id, vendor, { schemaVersion: 1, operation: 'backup', requestId: randomUUID() }, 'Back it up')).rejects.toThrow('tenant_unavailable')
      const target = { host: w.host, tenantId: w.slug, database: w.database, filestore: w.database, registryRevision: 3 }
      const snapshotRevision = (await published()).snapshotRevision
      await expect(publishRegistryMutation(production.pool, registry, vendor, { controlTenantId: w.id, expectedSnapshotRevision: snapshotRevision, reason: 'Enable it again', target: { ...target, enabled: true, retired: false } })).rejects.toMatchObject({ code: 'tenant_hosted_elsewhere' })
      const request = randomUUID(), planDigest = 'b'.repeat(64)
      await production.pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
        VALUES($1,$2,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),'{}'::jsonb,$3,'not_cancellable','no_subscription')`, [request, customer, planDigest])
      const deletion = tenantDeletionActor({ installationId: 'tenant-move-test' } as Config, { requestId: request, planDigest, mode: 'retire', enabled: false })
      await expect(publishRegistryMutation(production.pool, registry, deletion, { controlTenantId: w.id, expectedSnapshotRevision: snapshotRevision, reason: 'Stop access', target: { ...target, enabled: false, retired: true } })).rejects.toMatchObject({ code: 'tenant_hosted_elsewhere' })
      expect(await binding(production, w)).toMatchObject({ enabled: false, retired: false, registry_revision: 2 })
      await noBarrier()
    })
  })

  it('schema_104: the registry audit holds the host operator as uid 0 and nobody else below 1', async () => {
    const w = await workspace(production)
    const insert = (issuer: string, uid: number) => transaction(production.pool, async client => {
      await client.query("INSERT INTO shared_registry_audit(snapshot_revision,control_tenant_id,actor_uid,issuer,reason,after_target) VALUES((SELECT COALESCE(max(snapshot_revision),0)+100000 FROM shared_registry_audit),$1,$2,$3,'Constraint check','{}')", [w.id, uid, issuer])
      throw new Error('accepted')
    })
    await expect(insert('operator', 0)).rejects.toThrow('accepted')
    await expect(insert(vendor.issuer, 7)).rejects.toThrow('accepted')
    for (const [issuer, uid] of [[vendor.issuer, 0], ['operator', -1], [vendor.issuer, -1]] as const) await expect(insert(issuer, uid)).rejects.toThrow('shared_registry_audit_actor_uid_check')
  })

  describe('schema_104 on a database at version 103, whose registry mutations bound any SaaS tenant', () => {
    const MOVE_VERSION = 104
    let before = ''
    const pools: Pool[] = []

    beforeAll(async () => {
      before = await newDatabase('movebefore')
      const pool = createPool(databaseUrl(before), { max: 1 })
      try { await migrateBelow(pool, MOVE_VERSION) } finally { await pool.end() }
    })
    afterEach(async () => { for (const pool of pools.splice(0)) await pool.end() })

    /** A copy of the version 103 database, for one test. */
    async function at103(): Promise<Plane> {
      const name = await newDatabase('moveat103', before)
      const pool = createPool(databaseUrl(name), { max: 6 })
      pools.push(pool)
      return { pool, runtimeUrl: await roleUrl(url!, RUNTIME_ROLE, name) }
    }
    async function bound(on: Plane, hostingModel: string, enabled = true): Promise<Workspace> {
      const w = await workspace(on)
      await on.pool.query('UPDATE tenants SET hosting_model=$2 WHERE id=$1', [w.id, hostingModel])
      if (!enabled) await on.pool.query('UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [w.id])
      return w
    }
    async function unbound(on: Plane, hostingModel: string): Promise<string> {
      const id = randomUUID()
      await on.pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,'Unbound','saas',$2,$3,true,'active')", [id, hostingModel, `move-${id}`])
      return id
    }
    const retire = (on: Plane, w: Workspace) => on.pool.query('UPDATE shared_registry_bindings SET enabled=false,retired=true,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [w.id])
    const setStatus = (on: Plane, w: Workspace, status: string) => on.pool.query('UPDATE tenants SET status=$2,operations_enabled=false WHERE id=$1', [w.id, status])
    /** A deletion request of the workspace that is `deleting`, with its plan frozen. */
    async function deleting(on: Plane, w: Workspace): Promise<string> {
      const customer = await customerOf(on, w), request = randomUUID()
      const plan = await buildDeletionPlan(on.pool, { id: request, customer_id: customer })
      await on.pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
        VALUES($1,$2,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),$3,$4,'not_cancellable','no_subscription')`, [request, customer, plan, planDigestOf(plan)])
      return request
    }
    /** One pass of the deletion runner; returns the state of each step of the request. The gate lets a deletion run and refuses the workspace's identity, so a run stops at its commit, before anything is deleted. */
    async function runDeletion(on: Plane, request: string): Promise<Record<string, string>> {
      const armed = { state: 'armed' as const, armedAt: 0, matureAt: 0, expiresAt: Number.MAX_SAFE_INTEGER }
      const effects: Pick<DeletionEffects, 'arm' | 'status' | 'stage'> = { arm: async () => armed, status: async () => armed, stage: async () => ({ verdict: 'refused', code: 'identity_marker_mismatch' }) }
      await runTenantDeletions({ pool: on.pool, config: { installationId: 'tenant-move-test' } as Config, effects: effects as DeletionEffects, enabled: true, registryPath: registry })
      return Object.fromEntries((await on.pool.query('SELECT step,state FROM tenant_deletion_steps WHERE request_id=$1', [request])).rows.map(row => [row.step, row.state]))
    }
    /** Disables the route of a workspace as the vendor does. */
    async function disableRoute(on: Plane, w: Workspace) {
      const { registry_revision: revision } = await binding(on, w)
      await publishRegistryMutation(on.pool, registry, vendor, { controlTenantId: w.id, expectedSnapshotRevision: (await published()).snapshotRevision, reason: 'Disable the route',
        target: { host: w.host, tenantId: w.slug, database: w.database, filestore: w.database, enabled: false, retired: false, registryRevision: revision + 1 } })
    }
    const models = async (on: Plane) => Object.fromEntries((await on.pool.query('SELECT id,hosting_model FROM tenants')).rows.map(row => [row.id, row.hosting_model]))

    it('makes a dedicated tenant with a binding, enabled or not, a shared one, keeps its route published, and leaves the others as they were', async () => {
      const on = await at103()
      const routed = await bound(on, 'dedicated_managed'), disabled = await bound(on, 'dedicated_managed', false), shared = await bound(on, 'shared_managed')
      const dedicated = await unbound(on, 'dedicated_managed'), hosted = await unbound(on, 'customer_hosted')
      const bindings = async () => (await on.pool.query('SELECT * FROM shared_registry_bindings ORDER BY control_tenant_id')).rows
      const boundBefore = await bindings()

      expect(await migrate(on.pool)).toMatchObject({ before: MOVE_VERSION - 1 })

      expect(await models(on)).toEqual({ [routed.id]: 'shared_managed', [disabled.id]: 'shared_managed', [shared.id]: 'shared_managed', [dedicated]: 'dedicated_managed', [hosted]: 'customer_hosted' })
      expect(await bindings()).toEqual(boundBefore)
      await publish(on)
      expect((await published()).targets).toHaveLength(3)
      expect(await publishedTarget(routed)).toMatchObject({ host: routed.host, enabled: true })
      expect(await publishedTarget(disabled)).toMatchObject({ host: disabled.host, enabled: false })
    })

    it('settles a deleted customer-hosted tenant by its binding, and leaves one without a binding as it was', async () => {
      const on = await at103(), w = await bound(on, 'customer_hosted'), hosted = await unbound(on, 'customer_hosted')
      await retire(on, w)
      await setStatus(on, w, 'deleted')
      expect(await migrate(on.pool)).toMatchObject({ before: MOVE_VERSION - 1 })
      expect(await models(on)).toEqual({ [w.id]: 'shared_managed', [hosted]: 'customer_hosted' })
    })

    it('refuses a live customer-hosted tenant with a binding, changes nothing, and names the SQL that settles it', async () => {
      const on = await at103()
      const routed = await bound(on, 'customer_hosted'), disabled = await bound(on, 'customer_hosted', false), leaving = await bound(on, 'customer_hosted')
      await retire(on, leaving)
      await setStatus(on, leaving, 'deleting')
      const deleted = await bound(on, 'customer_hosted', false), dedicated = await bound(on, 'dedicated_managed'), hosted = await unbound(on, 'customer_hosted')
      await setStatus(on, deleted, 'deleted')
      const rows = await dump(on)

      const refusal = await migrate(on.pool).then(() => 'migrated', error => (error as Error).message)
      expect(refusal).toContain('customer_hosted_with_shared_binding')
      const correction = /UPDATE tenants [^;]*;/.exec(refusal)?.[0] ?? ''
      for (const w of [routed, disabled, leaving]) expect(correction).toContain(w.id)
      for (const id of [deleted.id, dedicated.id, hosted]) expect(refusal).not.toContain(id)
      // No hand-over exists for one the customer really hosts, so the message names no route for it, only where that is explained.
      expect(refusal).toContain('deploy/OPERATIONS.md, customer_hosted_with_shared_binding')
      expect(refusal).not.toContain('/v1/registry/mutations')
      expect(refusal).not.toMatch(/back to customer_hosted/)
      // The rows of schema_migrations are among them: the database is still at version 103.
      expect(await dump(on)).toEqual(rows)

      expect((await on.pool.query(correction)).rowCount).toBe(3)
      expect(await migrate(on.pool)).toMatchObject({ before: MOVE_VERSION - 1 })
      expect(await models(on)).toEqual({ ...Object.fromEntries([routed, disabled, leaving, deleted, dedicated].map(w => [w.id, 'shared_managed'])), [hosted]: 'customer_hosted' })
    })

    it('leaves a route that a registry mutation can disable', async () => {
      const on = await at103(), w = await bound(on, 'dedicated_managed')
      await migrate(on.pool)
      await vendorAccount(on.pool, ['sales_manager', 'operations'], vendor.actorUid)
      await publish(on)
      await disableRoute(on, w)
      expect(await binding(on, w)).toMatchObject({ enabled: false, registry_revision: 2 })
      expect(await publishedTarget(w)).toMatchObject({ enabled: false })
    })

    it.each([['enabled', true], ['disabled', false]] as const)('lets the deletion of its tenant retire the route: %s', async (_name, enabled) => {
      const on = await at103(), w = await bound(on, 'dedicated_managed', enabled)
      await migrate(on.pool)
      await publish(on)
      expect(await runDeletion(on, await deleting(on, w))).toEqual({ preflight: 'done', stop_access: 'done', commit: 'pending' })
      expect(await binding(on, w)).toMatchObject({ enabled: false, retired: true })
      expect(await publishedTarget(w)).toMatchObject({ enabled: false, retired: true })
    })

    it('lets a deletion that was withdrawn after it had retired the route reinstate it', async () => {
      const on = await at103(), w = await bound(on, 'dedicated_managed')
      const request = await deleting(on, w)
      // What the release before left: access stopped, then the request withdrawn before the commit.
      await on.pool.query("INSERT INTO tenant_deletion_steps(request_id,step,state,evidence) VALUES($1,'stop_access','done',$2)", [request, { prior: { registry_enabled: true, operations_enabled: true, tenant_status: 'active' } }])
      await retire(on, w)
      await setStatus(on, w, 'deleting')
      await on.pool.query("UPDATE tenant_deletion_requests SET state='withdrawn',withdrawn_at=now(),withdrawn_by='vendor',withdrawn_actor='t',withdraw_reason='Kept' WHERE id=$1", [request])

      await migrate(on.pool)
      await publish(on)
      expect(await runDeletion(on, request)).toEqual({ stop_access: 'done', reinstate: 'done' })
      expect(await binding(on, w)).toMatchObject({ enabled: true, retired: false, registry_revision: 3 })
      expect(await publishedTarget(w)).toMatchObject({ enabled: true, retired: false })
      expect((await on.pool.query('SELECT status,operations_enabled FROM tenants WHERE id=$1', [w.id])).rows).toEqual([{ status: 'active', operations_enabled: true }])
    })
  })
})
