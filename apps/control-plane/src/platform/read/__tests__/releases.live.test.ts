import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { chmod, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import {
  HOST_RELEASE_STALE_AFTER_SECONDS, PLATFORM_READ_PAGE_SIZE, hostReleaseFileSchema, platformCatalogListSchema, platformHostReleaseListSchema,
  type HostReleaseFile, type PlatformHostRelease,
} from '@liwan/commercial-contracts/platform/read'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { runReadOnly } from './read-only-pool.js'
import { askAs, auditRows, expectInvalidInput, expectNoMarker, grantedActor, marker } from './workspace-fixtures.js'
import { RELEASE_ROUTES } from '../releases.js'
import type { ReadSources } from '../sources.js'

// The host routes read the report directory and the clock from this holder, which each test sets.
const held = vi.hoisted(() => ({ sources: {} as ReadSources, now: new Date('2026-12-22T10:00:00Z') }))
vi.mock('../../routes.js', async original => (await import('./mount-routes.js')).withRoutes(await original<typeof import('../../routes.js')>(),
  (await import('../releases.js')).createReleaseRoutes(() => held.sources, () => held.now)))

const CATALOG = '/v1/platform/releases/catalog'
const HOSTS = '/v1/platform/releases/hosts'
const FAR_FUTURE = Date.UTC(2100, 0, 1)
const commit = 'c'.repeat(40)
const ref = 'refs/tags/release/19.0.1.0.6'

describe.skipIf(!url)('platform read: releases (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  /** Proves the route refuses an actor without `releases.read` with the one 403 answer and a `refused` audit row naming the route. */
  async function expectRefused(path: string, route: string) {
    const actor = await grantedActor(pool, 'audit.read')
    expect(await askAs(pool, actor, path)).toEqual({ status: 403, data: { code: 'forbidden', message: 'Forbidden' } })
    expect(await auditRows(pool, actor)).toEqual([{ capability: 'releases.read', method: 'POST', route, target: null, result: 'refused', status: 403, code: 'forbidden' }])
  }

  describe('releases.catalog', () => {
    const later = (seconds: number) => new Date(FAR_FUTURE + seconds * 1000).toISOString()

    async function insertEntry(fixture: { version?: string; status?: 'draft' | 'validated' | 'published'; solution?: unknown; createdAt: string; sha?: string }) {
      const id = randomUUID(), status = fixture.status ?? 'validated'
      await pool.query('INSERT INTO catalog_entries(id,version,status,solution,source_sha256,created_at,published_at) VALUES($1,$2,$3,$4,$5,$6,$7)',
        [id, fixture.version ?? `readrel-${id}`, status, JSON.stringify(fixture.solution ?? { base_modules: [], tiers: [] }), fixture.sha ?? 'f'.repeat(64), fixture.createdAt, status === 'published' ? fixture.createdAt : null])
      return id
    }
    async function insertEvent(subject: string, action: 'catalog.imported' | 'catalog.publish', actor: string, reason: string) {
      await pool.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)', [randomUUID(), actor, action, subject, reason])
    }
    const total = async () => (await pool.query<{ n: number }>('SELECT count(*)::int AS n FROM catalog_entries')).rows[0]!.n
    const listOf = async (actor: number, input: Record<string, unknown> = {}) => platformCatalogListSchema.parse((await askAs(pool, actor, CATALOG, input)).data)
    /** The scratch database keeps the fixtures of earlier runs, so a test finds its own entries on whichever page they sit. */
    async function entriesOf(actor: number, ids: string[]) {
      const found = []
      for (let page = 1, seen = 0; page === 1 || seen < (await total()); page += 1) {
        const items = (await listOf(actor, { page })).items
        seen += items.length
        found.push(...items.filter(item => ids.includes(item.id)))
        if (!items.length) break
      }
      return found
    }

    it('refuses an actor without the capability with 403 and a refused audit row', async () => {
      await expectRefused(CATALOG, 'releases.catalog')
    })

    it('lists newest first with the solution summary and the staff names, and parses with the contract', async () => {
      const staff = (await pool.query<{ id: string }>("INSERT INTO vendor_accounts(email,display_name) VALUES($1,'Staff Reader') RETURNING id", [`readrel-${randomUUID()}@example.test`])).rows[0]!.id
      const published = await insertEntry({ status: 'published', createdAt: later(20), solution: { base_modules: ['core', 'Not Technical'], tiers: [{ id: 'crm', name: 'CRM', sellable: true }, { id: 'core', name: 'Core' }, { id: 'Bad Id', name: 'x' }] } })
      const imported = await insertEntry({ status: 'validated', createdAt: later(10) })
      await insertEvent(published, 'catalog.imported', 'operator', 'import reason')
      await insertEvent(published, 'catalog.publish', `account:${staff}`, 'publish reason')
      await insertEvent(imported, 'catalog.imported', `account:${staff}`, 'import reason')
      const actor = await grantedActor(pool, 'releases.read')
      expect(await listOf(actor)).toMatchObject({ total: await total(), page: 1, page_size: PLATFORM_READ_PAGE_SIZE })
      expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result])).toEqual([['releases.catalog', null, 'authorized'], ['releases.catalog', null, 'succeeded']])
      const [first, second] = await entriesOf(actor, [published, imported])
      expect(first).toMatchObject({
        id: published, status: 'published', imported_by: 'operator', published_by: 'Staff Reader', published_at: later(20),
        solution: { base_modules: ['core'], tiers: [{ id: 'crm', name: 'CRM', sellable: true }, { id: 'core', name: 'Core', sellable: false }] },
      })
      expect(second).toMatchObject({ id: imported, status: 'validated', imported_by: 'Staff Reader', published_by: null, published_at: null })
    })

    it('lists a version of the longest length the importer accepts instead of failing the page', async () => {
      const version = `readrel-${'v'.repeat(100 - 'readrel-'.length - 36)}${randomUUID()}`
      expect(version).toHaveLength(100)
      const id = await insertEntry({ version, createdAt: later(40) })
      const actor = await grantedActor(pool, 'releases.read')
      const answer = await askAs(pool, actor, CATALOG)
      expect(answer.status).toBe(200)
      expect((await entriesOf(actor, [id]))[0]?.version).toBe(version)
    })

    it('runs on a pool that refuses every statement that is not a read', async () => {
      const { answer, sql } = await runReadOnly(RELEASE_ROUTES.find(route => route.name === 'releases.catalog')!, pool, CATALOG)
      expect(answer.status).toBe(200)
      expect(sql.length).toBeGreaterThan(0)
    })

    it('answers a solution that is not the expected shape with an empty summary', async () => {
      const id = await insertEntry({ createdAt: later(30), solution: { tiers: 'nope', base_modules: { a: 1 } } })
      const actor = await grantedActor(pool, 'releases.read')
      expect((await entriesOf(actor, [id]))[0]?.solution).toEqual({ base_modules: [], tiers: [] })
    })

    it('pages at 25 with the true total, answers a page beyond the end with no items, and refuses a bad input with 422', async () => {
      for (let index = 0; index < 26; index += 1) await insertEntry({ createdAt: later(100 + index) })
      const actor = await grantedActor(pool, 'releases.read')
      const count = await total()
      expect(count).toBeGreaterThanOrEqual(26)
      expect((await listOf(actor, { page: 1 })).items).toHaveLength(25)
      expect(await listOf(actor, { page: 1 })).toMatchObject({ total: count })
      const beyond = Math.ceil(count / PLATFORM_READ_PAGE_SIZE) + 1
      expect(await listOf(actor, { page: beyond })).toMatchObject({ items: [], total: count, page: beyond })
      for (const input of [{ page: 0 }, { page: 10_001 }, { extra: 1 }]) await expectInvalidInput(pool, actor, CATALOG, input)
    })

    it('returns nothing outside the allow-list, whatever the solution, the source digest, the audit rows and the staff account hold', async () => {
      const secrets = [marker('description'), marker('feature'), marker('limit'), marker('tier-extra'), marker('audit-reason'), marker('password'), marker('sha')]
      const digest = secrets[6]!.toLowerCase().replaceAll(/[^a-z0-9]/g, '').padEnd(64, '0').slice(0, 64)
      const emailMarker = `secret-marker-email-${randomUUID()}`
      const staff = (await pool.query<{ id: string }>("INSERT INTO vendor_accounts(email,display_name,password_hash) VALUES($1,'Staff Secret Check',$2) RETURNING id", [`${emailMarker}@example.test`, secrets[5]])).rows[0]!.id
      const id = await insertEntry({
        status: 'published', createdAt: later(500), sha: digest,
        solution: {
          secret: secrets[3], base_modules: ['core'],
          tiers: [{ id: 'crm', name: 'CRM', sellable: true, description: secrets[0], features: [secrets[1]], limits: { users: 5 }, modules: [secrets[2]], secret: secrets[3] }],
        },
      })
      await insertEvent(id, 'catalog.imported', `account:${staff}`, secrets[4]!)
      await insertEvent(id, 'catalog.publish', `account:${staff}`, secrets[4]!)
      const actor = await grantedActor(pool, 'releases.read')
      const entries = await entriesOf(actor, [id])
      expect(entries).toHaveLength(1)
      expect(entries[0]).toMatchObject({ imported_by: 'Staff Secret Check', published_by: 'Staff Secret Check', solution: { tiers: [{ id: 'crm', name: 'CRM', sellable: true }] } })
      expectNoMarker(entries, [...secrets, digest, emailMarker])
    })
  })

  describe('releases.hosts', () => {
    const NOW = new Date('2026-12-22T10:00:00Z')
    let directory: string
    beforeEach(async () => {
      directory = await mkdtemp(join(tmpdir(), 'release-hosts-'))
      await chmod(directory, 0o755)
      held.sources = { backupReportDir: directory }
      held.now = NOW
    })
    afterEach(async () => {
      held.sources = {}
      await rm(directory, { recursive: true, force: true })
    })

    const at = (offsetSeconds: number) => new Date(NOW.getTime() + offsetSeconds * 1000).toISOString().replace('.000Z', 'Z')
    /** A host report as `deploy/release/host_report.py` writes it, built through the contract. */
    const reportOf = (hostId: string, observedAt: string): HostReleaseFile => hostReleaseFileSchema.parse({
      contract: 1, host_id: hostId, observed_at: observedAt, order: ['default'],
      pools: { default: { served: { commit, ref, at: observedAt }, run: { commit, ref, phase: 'upgrading', updatedAt: observedAt }, halted: { code: 'deploy_failed' }, grace: { commit, previous: 'd'.repeat(40), committedAt: observedAt, expiresAt: observedAt } } },
    })
    const write = async (hostId: string, content: unknown, mode = 0o644) => {
      const path = join(directory, `host-release.${hostId}.json`)
      await writeFile(path, typeof content === 'string' ? content : JSON.stringify(content))
      await chmod(path, mode)
    }
    const listOf = async (actor: number, input: Record<string, unknown> = {}) => platformHostReleaseListSchema.parse((await askAs(pool, actor, HOSTS, input)).data)
    const hostOf = async (hostId: string): Promise<PlatformHostRelease> => {
      const found = (await listOf(await grantedActor(pool, 'releases.read'))).items.find(item => item.host_id === hostId)
      expect(found).toBeDefined()
      return found!
    }

    it('refuses an actor without the capability with 403 and a refused audit row', async () => {
      await expectRefused(HOSTS, 'releases.hosts')
    })

    it('says so when no directory is configured, when it is not usable and when it holds no report', async () => {
      const actor = await grantedActor(pool, 'releases.read')
      held.sources = {}
      expect(await listOf(actor)).toEqual({ items: [], total: 0, page: 1, page_size: PLATFORM_READ_PAGE_SIZE, stale_after_seconds: HOST_RELEASE_STALE_AFTER_SECONDS, truncated: false, note: 'host_reports_not_configured' })
      await chmod(directory, 0o775)
      held.sources = { backupReportDir: directory }
      expect((await listOf(actor)).note).toBe('host_reports_not_configured')
      await chmod(directory, 0o755)
      await writeFile(join(directory, 'tenant-one.json'), '{}')
      expect(await listOf(actor)).toMatchObject({ items: [], total: 0, truncated: false, note: 'no_host_reports' })
    })

    it('round-trips a file the reporter wrote through the route, with its age and the threshold', async () => {
      const observed = at(-90)
      await write('host-one', reportOf('host-one', observed))
      const actor = await grantedActor(pool, 'releases.read')
      const data = await listOf(actor)
      expect(data).toMatchObject({ total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE, stale_after_seconds: 1800 })
      expect(data.note).toBeUndefined()
      expect(data.items).toEqual([{
        host_id: 'host-one', state: 'reported', observed_at: observed, age_seconds: 90, stale: false,
        pools: [{ pool_id: 'default', ...reportOf('host-one', observed).pools.default }],
      }])
      expect((await auditRows(pool, actor)).map(row => [row.route, row.result])).toEqual([['releases.hosts', 'authorized'], ['releases.hosts', 'succeeded']])
    })

    it('marks a report stale once it is older than the threshold, and one dated more than a minute ahead', async () => {
      for (const [id, offset] of [['at-limit', -1800], ['past-limit', -1801], ['ahead-ok', 60], ['ahead-bad', 61], ['now', 0]] as const) await write(id, reportOf(id, at(offset)))
      const stale = async (id: string) => (await hostOf(id)).stale
      expect([await stale('at-limit'), await stale('past-limit'), await stale('ahead-ok'), await stale('ahead-bad'), await stale('now')]).toEqual([false, true, false, true, false])
      expect((await hostOf('ahead-bad')).age_seconds).toBe(0)
    })

    it('reports an invalid, oversize, foreign, unsafe or linked file as unreadable with only the host id, and never its content', async () => {
      const secret = marker('report-content')
      await write('bad-json', `{${secret}`)
      await write('extra-key', { ...reportOf('extra-key', at(0)), note: secret })
      await write('oversize', { ...reportOf('oversize', at(0)), padding: secret.repeat(1000) })
      await write('wrong-host', reportOf('another-host', at(0)))
      await write('writable', reportOf('writable', at(0)), 0o664)
      await symlink(join(directory, 'host-release.writable.json'), join(directory, 'host-release.linked.json'))
      const actor = await grantedActor(pool, 'releases.read')
      const answer = await askAs(pool, actor, HOSTS)
      const data = platformHostReleaseListSchema.parse(answer.data)
      expect(data.items.map(item => item.host_id)).toEqual(['bad-json', 'extra-key', 'linked', 'oversize', 'writable', 'wrong-host'])
      for (const item of data.items) expect(item).toEqual({ host_id: item.host_id, state: 'unreadable', observed_at: null, age_seconds: null, stale: true, pools: [] })
      expectNoMarker(answer, [secret])
    })

    it('pages at 25 with the true total, caps the files at 32 and says it did, answers a page beyond the end with no items, and refuses a bad input with 422', async () => {
      for (let index = 0; index < 34; index += 1) await write(`host-${String(index).padStart(2, '0')}`, reportOf(`host-${String(index).padStart(2, '0')}`, at(0)))
      const actor = await grantedActor(pool, 'releases.read')
      expect((await listOf(actor, { page: 1 })).items).toHaveLength(25)
      expect(await listOf(actor, { page: 1 })).toMatchObject({ truncated: true })
      expect(await listOf(actor, { page: 2 })).toMatchObject({ total: 32, page: 2, truncated: true })
      expect((await listOf(actor, { page: 2 })).items).toHaveLength(7)
      expect(await listOf(actor, { page: 3 })).toMatchObject({ items: [], total: 32, page: 3 })
      for (const input of [{ page: 0 }, { page: 10_001 }, { extra: 1 }]) await expectInvalidInput(pool, actor, HOSTS, input)
    })

    it('is not truncated at exactly 32 reports, and lists no host for the backup evidence files that share the directory', async () => {
      for (let index = 0; index < 32; index += 1) await write(`host-${String(index).padStart(2, '0')}`, reportOf(`host-${String(index).padStart(2, '0')}`, at(0)))
      for (const evidence of ['drill', 'watch']) await write(evidence, { ...reportOf('host-evidence', at(0)), host_id: evidence })
      const actor = await grantedActor(pool, 'releases.read')
      const data = await listOf(actor, { page: 2 })
      expect(data).toMatchObject({ total: 32, truncated: false })
      expect((await listOf(actor, { page: 1 })).items.map(item => item.host_id)).not.toContain('drill')
      expect([...(await listOf(actor, { page: 1 })).items, ...data.items].map(item => item.host_id)).not.toContain('watch')
    })

    it('returns nothing from a neighbouring file in the directory, nor any key outside the contract', async () => {
      const secrets = [marker('backup-report'), marker('other-file')]
      await write('host-one', reportOf('host-one', at(0)))
      await writeFile(join(directory, 'tenant-one.json'), JSON.stringify({ source: secrets[0] }))
      await writeFile(join(directory, 'notes.txt'), secrets[1]!)
      const answer = await askAs(pool, await grantedActor(pool, 'releases.read'), HOSTS)
      expect(platformHostReleaseListSchema.parse(answer.data).items.map(item => item.host_id)).toEqual(['host-one'])
      expectNoMarker(answer, secrets)
    })
  })
})
