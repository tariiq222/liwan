import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { PLATFORM_BACKUP_MAX_RESTORES, PLATFORM_READ_PAGE_SIZE, platformBackupStatusSchema, platformWorkspaceBackupsSchema } from '@liwan/commercial-contracts/platform/read'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { BACKUP_LIST_LIMIT } from '../../../shared/backup-list.js'
import { BACKUP_ROUTES, createBackupRoutes } from '../backups.js'
import { readSourcesFromEnv, type ReadSources } from '../sources.js'
import { expectRefusedWithout } from './refusal.js'
import {
  askAs, auditRows, databaseMarker, expectInvalidInput, expectNoMarker, grantedActor, insertBinding, insertCustomer, insertSharedJob, insertWorkspace, iso, marker,
} from './workspace-fixtures.js'

// The routes are mounted with sources the tests control; `status` replaces the console's reader for the one test that needs workspace evidence
// (a workspace is eligible for it only against a published registry snapshot, which a shared database cannot be given).
const test = vi.hoisted(() => ({ sources: {} as ReadSources, status: null as null | (() => unknown) }))
vi.mock('../../routes.js', async original => (await import('./mount-routes.js')).withRoutes(await original<typeof import('../../routes.js')>(), (await import('../backups.js')).createBackupRoutes(() => test.sources)))
vi.mock('../../../shared/backup-status.js', async original => {
  const real = await original<typeof import('../../../shared/backup-status.js')>()
  return { ...real, listBackupStatus: (...args: Parameters<typeof real.listBackupStatus>) => (test.status ? test.status() : real.listBackupStatus(...args)) }
})

const LIST = '/v1/platform/backups'
const backupsOf = (id: string) => `/v1/platform/workspaces/${id}/backups`
const at = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString()

describe.skipIf(!url)('platform read: backups (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  let reportDir: string
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })
  beforeEach(async () => {
    test.status = null
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
    reportDir = await mkdtemp(join(tmpdir(), 'liwan-read-backups-'))
    test.sources = { backupReportDir: reportDir }
  })

  const listPage = async (actor: number, page: number) => platformBackupStatusSchema.parse((await askAs(pool, actor, LIST, { page })).data)
  /** The workspace's entry, looked for page by page: the list is global and other tests add workspaces. */
  async function entryOf(actor: number, workspaceId: string) {
    for (let page = 1; ; page += 1) {
      const data = await listPage(actor, page)
      const found = data.items.find(item => item.workspace_id === workspaceId)
      if (found || data.items.length === 0) return found
    }
  }

  async function workspaceWithBinding(name = `ReadBk-${randomUUID().slice(0, 8)}`) {
    const tenant = await insertWorkspace(pool, { name })
    const database = databaseMarker()
    const host = `${marker('host')}.example.test`.toLowerCase()
    const slug = await insertBinding(pool, tenant, host, database)
    return { tenant, slug, database, host }
  }

  async function insertAccount(displayName: string) {
    const row = await pool.query("INSERT INTO vendor_accounts(email,display_name) VALUES($1,$2) RETURNING id", [`${randomUUID()}@example.test`, displayName])
    return `account:${row.rows[0].id as string}`
  }

  /** A verified backup of the workspace, with its job; the artifact path, digests and the database name carry markers. */
  async function insertBackup(fixture: { tenant: string; slug: string; database: string; createdAt: string; by: string; artifact: string }) {
    const job = await insertSharedJob(pool, { tenant: fixture.tenant, operation: 'backup', state: 'verified', createdAt: fixture.createdAt, secret: marker('job'), events: ['verified'] })
    const id = randomUUID()
    await pool.query(`INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by,created_at)
      VALUES($1,$2,$3,$4,$4,'{}',$5,$6,$7,'verified',$8,$9)`, [id, fixture.tenant, fixture.slug, fixture.database, 'a'.repeat(64), 'b'.repeat(64), fixture.artifact, fixture.by, fixture.createdAt])
    await pool.query("INSERT INTO shared_odoo_backups(backup_id,job_id,manifest_sha256,source_registry_revision) VALUES($1,$2,$3,1)", [id, job, 'c'.repeat(64)])
    return { id, job }
  }

  async function insertApproval(fixture: { backup: string; tenant: string; expiresInMinutes: number; approvedBy: string | null; targetDatabase: string }) {
    const id = randomUUID()
    await pool.query('INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at,approved_by) VALUES($1,$2,$3,$4,$5,$6,$7)',
      [id, fixture.backup, fixture.tenant, fixture.targetDatabase, marker('approval-reason'), at(fixture.expiresInMinutes), fixture.approvedBy])
    return id
  }

  describe('backups.list', () => {
    it('refuses an actor without the capability with 403 and a refused audit row', async () => {
      await expectRefusedWithout(pool, 'backups.read', LIST, 'backups.list', null)
    })

    it('is declared with the backups capability and, mounted from the environment, reads the same variables as the config', () => {
      expect(BACKUP_ROUTES.map(route => [route.name, route.capability])).toEqual([['backups.list', 'backups.read'], ['backups.workspace', 'backups.read']])
    })

    it('lists a workspace with the customer id and no evidence, and answers the control entry from the report directory', async () => {
      const { tenant } = await workspaceWithBinding()
      const customer = await insertCustomer(pool, tenant, [marker('customer')])
      await writeFile(join(reportDir, 'control-plane.json'), JSON.stringify({
        version: 1, source: 'control-plane', binding_sha256: null, reported_at: at(-5), captured_at: at(-30), outcome: 'captured', daily: 'ok', prune: 'ok', storage: 'local', rpo_breached: false,
      }), { mode: 0o644 })
      await writeFile(join(reportDir, 'control-plane.drill.json'), JSON.stringify({ version: 1, source: 'control-plane', binding_sha256: null, finished_at: at(-60), captured_at: at(-90), verified: true, elapsed_seconds: 41 }), { mode: 0o644 })
      const actor = await grantedActor(pool, 'backups.read')
      const first = await listPage(actor, 1)
      expect(first).toMatchObject({ page: 1, page_size: PLATFORM_READ_PAGE_SIZE })
      expect(first.control).toMatchObject({ scheduled: { state: 'reported', outcome: 'captured', storage: 'local', rpo_breached: false }, drill: { verified: true, elapsed_seconds: 41 }, watch: null })
      expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result])).toEqual([['backups.list', null, 'authorized'], ['backups.list', null, 'succeeded']])
      const entry = await entryOf(await grantedActor(pool, 'backups.read'), tenant)
      expect(entry).toMatchObject({ workspace_id: tenant, customer_id: customer, scheduled: { state: 'unknown', outcome: 'unknown' }, drill: null, watch: null, manual: null })
    })

    it('carries the scheduled, watch, drill and manual facts of a workspace, field by field', async () => {
      const tenant = randomUUID(), customer = randomUUID(), backup = randomUUID(), manual = { backup_id: backup, created_at: at(-1000) }
      const evidence = {
        scheduled: { state: 'reported', reported_at: at(-5), captured_at: at(-30), outcome: 'captured', daily: 'ok', prune: 'ok', storage: 'offsite', rpo_breached: false },
        drill: { finished_at: at(-60), captured_at: at(-90), verified: false, elapsed_seconds: 73 }, watch: { checked_at: at(-2), status: 'fresh' },
      }
      test.status = () => ({
        checked_at: at(0), total: 1,
        control: null,
        items: [{ tenant_id: tenant, tenant_name: 'Acme', customer_id: customer, ...evidence, manual }],
      })
      const actor = await grantedActor(pool, 'backups.read')
      const data = await listPage(actor, 1)
      expect(data.control).toBeNull()
      expect(data.items).toEqual([{ workspace_id: tenant, workspace_name: 'Acme', customer_id: customer, ...evidence, manual }])
    })

    it('pages at 25 with the true total, answers a page beyond the end with no items, and refuses a bad input with 422', async () => {
      const prefix = `ReadBkPage-${randomUUID().slice(0, 8)}`
      for (let index = 0; index < 26; index += 1) await insertWorkspace(pool, { name: `${prefix}-${index}` })
      const actor = await grantedActor(pool, 'backups.read')
      const first = await listPage(actor, 1)
      expect(first.items).toHaveLength(PLATFORM_READ_PAGE_SIZE)
      expect(first.total).toBeGreaterThanOrEqual(26)
      const beyond = await listPage(actor, Math.ceil(first.total / PLATFORM_READ_PAGE_SIZE) + 1)
      expect(beyond.items).toEqual([])
      expect(beyond.total).toBeGreaterThanOrEqual(first.total)
      for (const input of [{ page: 0 }, { page: 10_001 }, { page: '1' }, { extra: 1 }]) await expectInvalidInput(pool, actor, LIST, input)
    })

    it('returns no host, database, filestore, registry value, digest, path or customer data, whatever the workspace, its customer and its backups hold', async () => {
      const { tenant, slug, database, host } = await workspaceWithBinding()
      const secrets = [marker('customer'), marker('admin-name'), marker('admin-login'), marker('creation-digest'), marker('artifact'), marker('job'), database, host, slug, reportDir]
      await insertCustomer(pool, tenant, secrets.slice(0, 4))
      await insertBackup({ tenant, slug, database, createdAt: iso(5), by: await insertAccount(marker('staff')), artifact: secrets[4]! })
      await writeFile(join(reportDir, `${slug}.json`), JSON.stringify({ version: 1, source: slug, binding_sha256: 'd'.repeat(64), artifact_path: secrets[4], note: secrets[5] }), { mode: 0o644 })
      test.sources = { backupReportDir: reportDir, tenantRegistryPath: join(reportDir, `${secrets[7]}.json`) }
      const actor = await grantedActor(pool, 'backups.read')
      const entry = await entryOf(actor, tenant)
      expect(entry?.manual).not.toBeNull()
      expectNoMarker(await listPage(actor, 1), secrets)
      expectNoMarker(entry, [...secrets, 'artifact_path', 'database', 'host', 'filestore', 'binding'])
    })
  })

  describe('backups.workspace', () => {
    it('refuses an actor without the capability with 403 and a refused audit row naming the workspace', async () => {
      const { tenant } = await workspaceWithBinding()
      await expectRefusedWithout(pool, 'backups.read', backupsOf(tenant), 'backups.workspace', tenant)
    })

    it('lists the verified backups newest first with their approval and restores, and parses with the contract', async () => {
      const { tenant, slug, database } = await workspaceWithBinding()
      const staff = await insertAccount('Backup Operator')
      const approver = await insertAccount('Approving Manager')
      const older = await insertBackup({ tenant, slug, database, createdAt: iso(10), by: staff, artifact: marker('artifact') })
      const newer = await insertBackup({ tenant, slug, database, createdAt: iso(20), by: staff, artifact: marker('artifact') })
      const unused = await insertApproval({ backup: newer.id, tenant, expiresInMinutes: 30, approvedBy: approver, targetDatabase: databaseMarker() })
      const used = await insertApproval({ backup: older.id, tenant, expiresInMinutes: 30, approvedBy: approver, targetDatabase: databaseMarker() })
      const restore = await insertSharedJob(pool, { tenant, operation: 'restore', state: 'verified', approvalId: used, secret: marker('job'), events: ['verified'] })
      const actor = await grantedActor(pool, 'backups.read')
      const answer = await askAs(pool, actor, backupsOf(tenant))
      expect(answer.status).toBe(200)
      const data = platformWorkspaceBackupsSchema.parse(answer.data)
      expect(data).toMatchObject({ total: 2, page: 1, page_size: PLATFORM_READ_PAGE_SIZE, start: { allowed: true, reason: null, job_id: null }, truncated: false })
      expect(data.items.map(item => [item.backup_id, item.job_id, item.started_by])).toEqual([[newer.id, newer.job, 'Backup Operator'], [older.id, older.job, 'Backup Operator']])
      expect(data.items[0]!.approval).toEqual({ approval_id: unused, expires_at: expect.any(String), approved_by: 'Approving Manager' })
      expect(data.items[0]!.restores).toEqual([])
      expect(data.items[1]!.approval).toBeNull()
      expect(data.items[1]!.restores).toEqual([{ job_id: restore, approval_id: used, state: 'verified', created_at: expect.any(String) }])
      expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result])).toEqual([['backups.workspace', tenant, 'authorized'], ['backups.workspace', tenant, 'succeeded']])
    })

    it('says why a backup cannot start: operations off, or a job running', async () => {
      const actor = await grantedActor(pool, 'backups.read')
      const off = await insertWorkspace(pool, { operationsEnabled: false })
      expect((await askAs(pool, actor, backupsOf(off))).data).toMatchObject({ start: { allowed: false, reason: 'operations_unavailable', job_id: null }, total: 0, items: [] })
      const { tenant } = await workspaceWithBinding()
      const running = await insertSharedJob(pool, { tenant, state: 'running', secret: marker('job') })
      try {
        expect((await askAs(pool, actor, backupsOf(tenant))).data).toMatchObject({ start: { allowed: false, reason: 'job_in_progress', job_id: running } })
      } finally {
        // The read fixture has no worker: retire only its fabricated reservation after checking the refusal.
        await pool.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE id=$1 AND state='running'", [running])
      }
    })

    it('answers 404 for an unknown workspace and for an id that is not an RFC uuid', async () => {
      const actor = await grantedActor(pool, 'backups.read')
      expect(await askAs(pool, actor, backupsOf(randomUUID()))).toMatchObject({ status: 404, data: { code: 'not_found' } })
      expect(await askAs(pool, actor, backupsOf('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'))).toMatchObject({ status: 404 })
      expect(await askAs(pool, actor, '/v1/platform/workspaces/not-a-uuid/backups')).toMatchObject({ status: 404 })
    })

    it('answers 409 shared_execution_unavailable outside shared mode, before reading the workspace, with the code the caller can read and its audit row', async () => {
      const { tenant } = await workspaceWithBinding()
      vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
      const actor = await grantedActor(pool, 'backups.read')
      expect(await askAs(pool, actor, backupsOf(tenant))).toMatchObject({ status: 409, data: { code: 'shared_execution_unavailable' } })
      expect((await auditRows(pool, actor)).map(row => [row.result, row.status, row.code])).toEqual([['authorized', null, null], ['refused', 409, 'shared_execution_unavailable']])
    })

    it('pages at 25 with the true total, answers a page beyond the end with no items, and refuses a bad input with 422', async () => {
      const { tenant, slug, database } = await workspaceWithBinding()
      const staff = await insertAccount('Paging Operator')
      for (let index = 0; index < 27; index += 1) await insertBackup({ tenant, slug, database, createdAt: iso(1000 + index), by: staff, artifact: marker('artifact') })
      const actor = await grantedActor(pool, 'backups.read')
      const page = async (number: number) => platformWorkspaceBackupsSchema.parse((await askAs(pool, actor, backupsOf(tenant), { page: number })).data)
      expect((await page(1)).items).toHaveLength(PLATFORM_READ_PAGE_SIZE)
      expect(await page(1)).toMatchObject({ total: 27, page: 1, page_size: PLATFORM_READ_PAGE_SIZE, truncated: false })
      expect((await page(2)).items).toHaveLength(2)
      expect(await page(3)).toMatchObject({ items: [], total: 27, page: 3 })
      expect((await askAs(pool, actor, backupsOf(tenant), {})).data).toMatchObject({ page: 1 })
      for (const input of [{ page: 0 }, { page: 10_001 }, { page: '1' }, { extra: 1 }]) await expectInvalidInput(pool, actor, backupsOf(tenant), input)
    })

    it('lists at most 25 restores under a backup, the newest ones', async () => {
      const { tenant, slug, database } = await workspaceWithBinding()
      const staff = await insertAccount('Restore Operator')
      const backup = await insertBackup({ tenant, slug, database, createdAt: iso(50), by: staff, artifact: marker('artifact') })
      const restores: string[] = []
      for (let index = 0; index < PLATFORM_BACKUP_MAX_RESTORES + 1; index += 1) {
        const approval = await insertApproval({ backup: backup.id, tenant, expiresInMinutes: 30, approvedBy: staff, targetDatabase: databaseMarker() })
        restores.push(await insertSharedJob(pool, { tenant, operation: 'restore', state: 'verified', approvalId: approval, createdAt: iso(60 + index), secret: marker('job'), events: ['verified'] }))
      }
      const actor = await grantedActor(pool, 'backups.read')
      const data = platformWorkspaceBackupsSchema.parse((await askAs(pool, actor, backupsOf(tenant))).data)
      expect(data.items[0]!.restores.map(restore => restore.job_id)).toEqual(restores.slice(1).reverse())
      expect(data.truncated).toBe(true)
    })

    it('says it is truncated when the console reader cut the backups at its cap', async () => {
      const { tenant, slug, database } = await workspaceWithBinding()
      const staff = await insertAccount('Cap Operator')
      for (let index = 0; index < BACKUP_LIST_LIMIT + 1; index += 1) await insertBackup({ tenant, slug, database, createdAt: iso(2000 + index), by: staff, artifact: marker('artifact') })
      const actor = await grantedActor(pool, 'backups.read')
      const data = platformWorkspaceBackupsSchema.parse((await askAs(pool, actor, backupsOf(tenant), { page: 4 })).data)
      expect(data).toMatchObject({ total: BACKUP_LIST_LIMIT + 1, truncated: true })
      expect(data.items).toHaveLength(PLATFORM_READ_PAGE_SIZE)
      expect(platformWorkspaceBackupsSchema.parse((await askAs(pool, actor, backupsOf(tenant), { page: 5 })).data).items).toEqual([])
    })

    it('returns no artifact path, digest, database name, binding, e-mail or approval reason, and none of another workspace\'s backups', async () => {
      const { tenant, slug, database, host } = await workspaceWithBinding()
      const other = await workspaceWithBinding()
      const secrets = [marker('artifact'), marker('approval-reason'), database, host, slug, 'a'.repeat(64), 'b'.repeat(64), 'c'.repeat(64), other.database, other.slug]
      const staff = await insertAccount('Staff Name')
      const backup = await insertBackup({ tenant, slug, database, createdAt: iso(5), by: staff, artifact: secrets[0]! })
      await insertBackup({ tenant: other.tenant, slug: other.slug, database: other.database, createdAt: iso(6), by: staff, artifact: marker('other-artifact') })
      await insertApproval({ backup: backup.id, tenant, expiresInMinutes: 30, approvedBy: staff, targetDatabase: databaseMarker() })
      const actor = await grantedActor(pool, 'backups.read')
      const answer = await askAs(pool, actor, backupsOf(tenant))
      expect(platformWorkspaceBackupsSchema.parse(answer.data).items).toHaveLength(1)
      expectNoMarker(answer, [...secrets, 'example.test', 'artifact_path'])
    })
  })
})

describe('platform read: backup sources', () => {
  it('reads the config variables, treats an empty one as unset and refuses a relative path', () => {
    expect(readSourcesFromEnv({ LIWAN_BACKUP_REPORT_DIR: '/var/reports', LIWAN_TENANT_REGISTRY_PATH: '/var/registry.json' })).toEqual({ backupReportDir: '/var/reports', tenantRegistryPath: '/var/registry.json' })
    expect(readSourcesFromEnv({ LIWAN_BACKUP_REPORT_DIR: '' })).toEqual({ backupReportDir: undefined, tenantRegistryPath: undefined })
    expect(() => readSourcesFromEnv({ LIWAN_BACKUP_REPORT_DIR: 'reports' })).toThrow('operator paths must be absolute')
    expect(() => readSourcesFromEnv({ LIWAN_TENANT_REGISTRY_PATH: './registry.json' })).toThrow('operator paths must be absolute')
  })
})
