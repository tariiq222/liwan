import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Pool } from 'pg'
import { migrate, transaction } from '../db.js'
import { liveAiFeatures } from '../commercial/ai-ledger.js'
import { acceptObservation, collectUsage, type UsageObserveRunner } from '../commercial/usage-collector.js'
import { sharedRuntimeBusy } from '../commercial/scheduler.js'
import { writeSourceStatus, type WantedStatus } from '../entitlements/lifecycle.js'
import { insertRelease, markApplied } from '../entitlements/store.js'
import { seedTenant } from '../billing-source/__tests__/support.js'
import { REGISTRY_ADVISORY_LOCK } from '../shared/registry-store.js'
import { url } from './commercial-helpers.js'

const NOW = new Date('2026-10-07T10:00:00Z')
const GATES = { 'users.limit': [], 'storage.limit_mb': [], 'branches.extra_limit': [] }
const USAGE = { 'users.limit': 3, 'storage.limit_mb': 2, 'branches.extra_limit': 0 }
const ok = (database: string, over: Record<string, unknown> = {}) => ({ database, observed_at: '2026-10-07T09:59:00Z', usage: USAGE, limit_gates: GATES, ...over })

describe('usage observation gate (no database)', () => {
  const db = 'liwan_scratch_' + 'a'.repeat(32)
  it('accepts a fresh, limit-keyed observation of the bound database with its gates', () => {
    expect(acceptObservation(ok(db), db, NOW)).toEqual(ok(db))
  })
  it('carries the tenant\'s three AI values when its feature map has them, ignores a map without them, and refuses a malformed one', () => {
    const ai = { 'ai.balance.granted': 5, 'ai.allowance.trial': 6, 'ai.allowance.monthly': 0 }
    expect(acceptObservation(ok(db, { features: { 'users.limit': 3, ...ai } }), db, NOW)).toEqual({ ...ok(db), ai })
    expect(acceptObservation(ok(db, { features: { 'users.limit': 3 } }), db, NOW)).toEqual(ok(db))
    expect(acceptObservation(ok(db, { features: { ...ai, 'ai.balance.granted': -1 } }), db, NOW)).toBeNull()
    expect(acceptObservation(ok(db, { features: { 'ai.balance.granted': 5 } }), db, NOW)).toBeNull()
    expect(acceptObservation(ok(db, { features: { ...ai, 'ai.allowance.trial': 1.5 } }), db, NOW)).toBeNull()
  })
  it.each([
    ['another tenant database', ok('liwan_scratch_' + 'b'.repeat(32))],
    ['a stale sample', ok(db, { observed_at: '2026-10-07T09:44:59Z' })],
    ['a future sample', ok(db, { observed_at: '2026-10-07T10:06:00Z' })],
    ['a malformed time', ok(db, { observed_at: 'yesterday' })],
    ['a negative value', ok(db, { usage: { ...USAGE, 'users.limit': -1 } })],
    ['a fractional value', ok(db, { usage: { ...USAGE, 'users.limit': 1.5 } })],
    ['a unit key instead of a limit key', ok(db, { usage: { ...USAGE, users: 1 }, limit_gates: { ...GATES, users: [] } })],
    ['no metrics', ok(db, { usage: {}, limit_gates: {} })],
    ['a required metric missing', ok(db, { usage: { 'users.limit': 3, 'storage.limit_mb': 2 }, limit_gates: { 'users.limit': [], 'storage.limit_mb': [] } })],
    ['missing gates', ok(db, { limit_gates: undefined })],
    ['gates missing a metric', ok(db, { limit_gates: { 'users.limit': [], 'storage.limit_mb': [] } })],
    ['gates for an unobserved metric', ok(db, { limit_gates: { ...GATES, 'projects.max_projects': ['pmo.enabled'] } })],
    ['non-list gates', ok(db, { limit_gates: { ...GATES, 'users.limit': 'pmo.enabled' } })],
    ['non-string gate names', ok(db, { limit_gates: { ...GATES, 'users.limit': [1] } })],
  ])('refuses %s', (_name, observed) => {
    expect(acceptObservation(observed, db, NOW)).toBeNull()
  })
})

describe('usage collector yields to shared runtime jobs (no database)', () => {
  const rows = ['t1', 't2', 't3'].map(id => ({ tenant_id: id, database_name: 'liwan_scratch_' + id.repeat(16).slice(0, 32).replace(/[^a-f0-9]/g, 'a'), registry_revision: '1' }))
  const fakePool = () => ({
    connect: async () => ({ query: async () => ({ rows: [{ ok: true }] }), release() {} }),
    query: async (sql: string) => (String(sql).includes('SELECT x.tenant_id') || String(sql).startsWith('SELECT 1 FROM shared_registry_bindings') ? { rows, rowCount: rows.length } : { rows: [], rowCount: 0 }),
  })
  it('observes nothing while busy and reports busy', async () => {
    const seen: string[] = []
    const result = await collectUsage(fakePool() as never, { runner: async i => { seen.push(i.tenant_id); return null }, busy: async () => true, log: () => {} })
    expect(seen).toEqual([])
    expect(result).toMatchObject({ busy: true, recorded: 0 })
  })
  it('stops before the next tenant once a job claims the runtime', async () => {
    const seen: string[] = []
    let busy = false
    const result = await collectUsage(fakePool() as never, {
      runner: async i => { seen.push(i.tenant_id); busy = true; return null }, busy: async () => busy, log: () => {} })
    expect(seen).toEqual(['t1'])
    expect(result.busy).toBe(true)
  })
  it('skips only the tenant a job holds back and observes the rest', async () => {
    const seen: string[] = []
    const result = await collectUsage(fakePool() as never, { runner: async i => { seen.push(i.tenant_id); return null }, busy: async id => id === 't1', log: () => {} })
    expect(seen).toEqual(['t2', 't3'])
    expect(result.busy).toBe(true)
  })
  it('treats a failing busy check as busy and runs normally when idle', async () => {
    const seen: string[] = []
    const failing = await collectUsage(fakePool() as never, { runner: async i => { seen.push(i.tenant_id); return null }, busy: async () => { throw Error('x') }, log: () => {} })
    expect(seen).toEqual([]); expect(failing.busy).toBe(true)
    const idle = await collectUsage(fakePool() as never, { runner: async i => { seen.push(i.tenant_id); return null }, busy: async () => false, log: () => {} })
    expect(seen).toEqual(['t1', 't2', 't3']); expect(idle.busy).toBeUndefined()
  })
  it('sharedRuntimeBusy: runtime-gate directory, a running shared job, otherwise idle', async () => {
    const dir = realpathSync(mkdtempSync(join(tmpdir(), 'usage-busy-')))
    try {
      const state = join(dir, 'state'); mkdirSync(state)
      writeFileSync(join(dir, 'compose.yml'), ''); writeFileSync(join(dir, 'env'), '')
      const configPath = join(dir, 'runtime.json')
      writeFileSync(configPath, JSON.stringify({ schemaVersion: 1, projectName: 'liwan-shared-test', composeFile: join(dir, 'compose.yml'), envFile: join(dir, 'env'), stateDir: state, domainSuffix: 'example.test' }))
      let running = 0
      const pool = { query: async (sql: string) => { expect(sql).toContain("state='running' AND payload->>'operation' IS DISTINCT FROM 'capture'"); return { rows: [], rowCount: running } } }
      const busy = sharedRuntimeBusy(pool as never, { sharedRuntimeConfigPath: configPath } as never)
      expect(await busy()).toBe(false)
      mkdirSync(join(state, 'runtime-gate'))
      expect(await busy()).toBe(true)
      rmSync(join(state, 'runtime-gate'), { recursive: true })
      expect(await busy()).toBe(false)
      running = 1
      expect(await busy()).toBe(true)
      expect(await sharedRuntimeBusy(pool as never, {} as never)()).toBe(true) // no runtime config: the job check alone
    } finally { rmSync(dir, { recursive: true, force: true }) }
  })
  it('sharedRuntimeBusy: an invalid runtime config pauses collection and is logged as such', async () => {
    const dir = realpathSync(mkdtempSync(join(tmpdir(), 'usage-badcfg-')))
    try {
      const configPath = join(dir, 'runtime.json'); writeFileSync(configPath, '{not json')
      const pool = { query: async () => { throw new Error('the job check must not run') } }
      const logs: string[] = []
      expect(await sharedRuntimeBusy(pool as never, { sharedRuntimeConfigPath: configPath } as never, m => logs.push(m))()).toBe(true)
      expect(logs).toEqual(['invalid shared runtime config; usage collection stays paused'])
    } finally { rmSync(dir, { recursive: true, force: true }) }
  })
})

describe('usage collector lock connection (no database)', () => {
  const fake = (unlockFails: boolean) => {
    const released: unknown[] = []
    const client = { query: async (sql: string) => { if (sql.includes('pg_advisory_unlock') && unlockFails) throw Error('conn lost'); return { rows: [{ ok: true }] } }, release: (broken?: unknown) => { released.push(broken) } }
    return { pool: { connect: async () => client, query: async () => ({ rows: [], rowCount: 0 }) }, released }
  }
  it('releases the connection as broken when the unlock fails, healthy otherwise', async () => {
    const bad = fake(true); await collectUsage(bad.pool as never, { runner: async () => null })
    expect(bad.released).toEqual([true])
    const good = fake(false); await collectUsage(good.pool as never, { runner: async () => null })
    expect(good.released).toEqual([false])
  })
})

const suite = url ? describe : describe.skip
suite('usage collector (scratch control database)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => pool.end())

  async function tenant(enabled = true, opts: { state?: string; ops?: boolean } = {}) {
    const id = randomUUID(), hex = id.replaceAll('-', ''), database = `liwan_scratch_${hex}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Usage','saas','dedicated_managed',$2,$3)", [id, `inv-${id}`, opts.ops ?? true])
    const customer = randomUUID(), subscription = randomUUID(), revision = randomUUID()
    await pool.query('INSERT INTO customers(id,name,tenant_id) VALUES($1,$2,$3)', [customer, 'Usage', id])
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [subscription, customer, id])
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [revision, subscription, JSON.stringify({ entitlement: { features: {} } }), randomUUID()])
    await pool.query('UPDATE subscriptions SET applied_revision_id=$2, revision=1, state=$3 WHERE id=$1', [subscription, revision, opts.state ?? 'active'])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,$5,1)', [id, `t${hex}`, `t${hex}.usage.test`, database, enabled])
    return { id, database }
  }
  const latest = async (id: string) => (await pool.query('SELECT metrics,limit_gates,source FROM usage_snapshots WHERE tenant_id=$1 ORDER BY observed_at DESC,id DESC LIMIT 1', [id])).rows[0]
  const count = async (id: string) => (await pool.query('SELECT count(*)::int AS n FROM usage_snapshots WHERE tenant_id=$1', [id])).rows[0].n

  it('records the bound database usage with its gates and skips foreign, failing and disabled tenants', async () => {
    const good = await tenant(), foreign = await tenant(), failing = await tenant(), disabled = await tenant(false)
    const seen: string[] = []
    const runner: UsageObserveRunner = async ({ tenant_id, database }) => {
      seen.push(tenant_id)
      if (tenant_id === failing.id) throw Error('shared_effect_unverified')
      return ok(tenant_id === foreign.id ? good.database : database) as never
    }
    const result = await collectUsage(pool, { runner, now: () => NOW, limit: 1000 })
    expect(seen).not.toContain(disabled.id)
    expect(result.recorded).toBeGreaterThanOrEqual(1)
    expect(await latest(good.id)).toEqual({ metrics: USAGE, limit_gates: GATES, source: 'odoo.observe' })
    expect(await latest(foreign.id)).toBeUndefined()
    expect(await latest(failing.id)).toBeUndefined()
  })

  it('keeps the previous snapshot when a later observation is partial or fails', async () => {
    const t = await tenant()
    await collectUsage(pool, { runner: async ({ database }) => ok(database) as never, now: () => NOW, limit: 1000 })
    expect(await count(t.id)).toBe(1)
    const later = new Date('2026-10-07T10:05:00Z')
    const run = (observe: (database: string) => unknown) => collectUsage(pool, {
      runner: async ({ tenant_id, database }) => { if (tenant_id !== t.id) throw Error('skip'); return observe(database) as never },
      now: () => later, limit: 1000, log: () => {},
    })
    await run(d => ok(d, { limit_gates: undefined, observed_at: '2026-10-07T10:04:00Z' }))
    await run(d => ok(d, { usage: { 'users.limit': 0 }, limit_gates: { 'users.limit': [] }, observed_at: '2026-10-07T10:04:00Z' }))
    await run(() => { throw Error('shared_effect_unverified') })
    expect(await count(t.id)).toBe(1)
    expect((await latest(t.id)).metrics).toEqual(USAGE)
  })

  it('drops a sample when the binding moved while it was observed', async () => {
    const moved = await tenant()
    const runner: UsageObserveRunner = async ({ tenant_id, database }) => {
      if (tenant_id !== moved.id) throw Error('skip')
      await pool.query('UPDATE shared_registry_bindings SET registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [moved.id])
      return ok(database) as never
    }
    await collectUsage(pool, { runner, now: () => NOW, limit: 1000 })
    expect(await latest(moved.id)).toBeUndefined()
  })

  it('observes every usable tenant (any state but suspended) of operational tenants', async () => {
    const live = await tenant(true, { state: 'past_due' }), suspended = await tenant(true, { state: 'suspended' }),
      cancelled = await tenant(true, { state: 'cancelled' }), off = await tenant(true, { ops: false })
    const seen: string[] = []
    await collectUsage(pool, { runner: async ({ tenant_id }) => { seen.push(tenant_id); throw Error('x') }, now: () => NOW, limit: 1000, log: () => {} })
    for (const t of [live, cancelled]) expect(seen).toContain(t.id)
    for (const t of [suspended, off]) expect(seen).not.toContain(t.id)
  })

  it('orders by last attempt, oldest first, and a tenant that always fails does not stay at the head', async () => {
    await pool.query('DELETE FROM usage_collection_attempts')
    const a = await tenant(), b = await tenant(), c = await tenant(), fresh = await tenant()
    await pool.query("INSERT INTO usage_collection_attempts(tenant_id,attempted_at) VALUES($1,now()-interval '3 hours'),($2,now()-interval '2 hours'),($3,now()-interval '1 hour')", [a.id, c.id, b.id])
    const mine = new Set<string>([a.id, b.id, c.id, fresh.id])
    const seen: string[] = []
    await collectUsage(pool, { runner: async ({ tenant_id }) => { if (mine.has(tenant_id)) seen.push(tenant_id); throw Error('always fails') }, now: () => NOW, limit: 1000, log: () => {} })
    expect(seen).toEqual([fresh.id, a.id, c.id, b.id])
    // One tenant per run: the failing head moves to the back, so every tenant is reached.
    await pool.query('DELETE FROM usage_collection_attempts')
    const picks: string[] = []
    for (let i = 0; i < 4; i++) await collectUsage(pool, { runner: async ({ tenant_id }) => { picks.push(tenant_id); throw Error('always fails') }, now: () => NOW, limit: 1, log: () => {} })
    expect(new Set(picks).size).toBe(4)
  })

  it('cancels a hung observation with the runner signal', async () => {
    await pool.query('DELETE FROM usage_collection_attempts')
    await tenant()
    let signal: AbortSignal | undefined
    const result = await collectUsage(pool, { runner: ({ signal: s }) => { signal = s; return new Promise(() => {}) }, now: () => NOW, limit: 1, timeout_ms: 20, log: () => {} })
    expect(result).toMatchObject({ recorded: 0, skipped: 1 })
    expect(signal?.aborted).toBe(true)
  })

  it('stops taking targets once the time budget is spent', async () => {
    await tenant(); await tenant()
    const seen: string[] = []
    let elapsed = 0
    await collectUsage(pool, { runner: async ({ tenant_id }) => { seen.push(tenant_id); elapsed += 200; throw Error('slow') }, now: () => NOW, clock: () => elapsed, limit: 1000, budget_ms: 50, log: () => {} })
    expect(seen).toHaveLength(1)
  })

  it('lets only one collector run at a time', async () => {
    await tenant()
    let release!: () => void
    const gate = new Promise<void>(r => { release = r })
    const first = collectUsage(pool, { runner: async () => { await gate; throw Error('x') }, now: () => NOW, limit: 1, log: () => {} })
    await new Promise(r => setTimeout(r, 100))
    const second = await collectUsage(pool, { runner: async () => { throw Error('must not run') }, now: () => NOW, limit: 1, log: () => {} })
    expect(second.locked).toBe(true)
    release()
    expect((await first).locked).toBe(false)
  })

  it('uses its own lock: a held registry lock does not stop a run, and a run does not block the registry lock', async () => {
    await tenant()
    const registry = await pool.connect()
    const probe = await pool.connect()
    try {
      await registry.query('SELECT pg_advisory_lock($1)', [REGISTRY_ADVISORY_LOCK])
      const held = await collectUsage(pool, { runner: async () => { throw Error('x') }, now: () => NOW, limit: 1, log: () => {} })
      expect(held.locked).toBe(false)
      await registry.query('SELECT pg_advisory_unlock($1)', [REGISTRY_ADVISORY_LOCK])
      let release!: () => void
      const gate = new Promise<void>(r => { release = r })
      let started!: () => void
      const running = new Promise<void>(r => { started = r })
      const run = collectUsage(pool, { runner: async () => { started(); await gate; throw Error('x') }, now: () => NOW, limit: 1, log: () => {} })
      await running
      expect((await probe.query('SELECT pg_try_advisory_lock($1) AS ok', [REGISTRY_ADVISORY_LOCK])).rows[0].ok).toBe(true)
      await probe.query('SELECT pg_advisory_unlock($1)', [REGISTRY_ADVISORY_LOCK])
      release()
      expect((await run).locked).toBe(false)
    } finally { registry.release(); probe.release() }
  })

  it('stops before the next target on the stop signal and records no attempt for unobserved targets', async () => {
    await pool.query('DELETE FROM usage_collection_attempts')
    await tenant(); await tenant(); await tenant()
    const stop = new AbortController()
    const seen: string[] = []
    const result = await collectUsage(pool, { runner: async ({ tenant_id }) => { seen.push(tenant_id); stop.abort(); throw Error('x') }, now: () => NOW, limit: 1000, log: () => {}, signal: stop.signal })
    expect(seen).toHaveLength(1)
    expect(result.locked).toBe(false)
    expect((await pool.query('SELECT count(*)::int AS n FROM usage_collection_attempts')).rows[0].n).toBe(1)
    const before = await collectUsage(pool, { runner: async () => { throw Error('must not run') }, now: () => NOW, signal: stop.signal })
    expect(before).toEqual({ recorded: 0, skipped: 0, locked: false })
  })

  it('aborts an in-flight observation when the stop signal fires', async () => {
    await pool.query('DELETE FROM usage_collection_attempts')
    await tenant()
    const stop = new AbortController()
    let sig: AbortSignal | undefined
    const run = collectUsage(pool, { runner: ({ signal }) => { sig = signal; return new Promise(() => {}) }, now: () => NOW, limit: 1, log: () => {}, signal: stop.signal })
    await new Promise(r => setTimeout(r, 100))
    stop.abort()
    await run
    expect(sig?.aborted).toBe(true)
  })

  describe('a workspace without a billing subscription', () => {
    /** A workspace the billing source feeds: a customer linked by customers.tenant_id, a delivered release and no `subscriptions` row. */
    async function unbilled(opts: { delivered?: boolean; linked?: boolean } = {}) {
      const id = await seedTenant(pool), customer = randomUUID()
      await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Unbilled',$2)", [customer, opts.linked === false ? null : id])
      if (opts.delivered !== false) {
        const release = randomUUID()
        await insertRelease(pool, { id: release, tenantId: id, source: 'billing_source', revisionId: randomUUID(),
          entitlement: { modules: ['liwan_core'], features: { 'tasks.enabled': true }, digest: '1'.repeat(64), compiler_version: 1 } })
        await markApplied(pool, release)
      }
      const database = (await pool.query('SELECT database_name FROM shared_registry_bindings WHERE control_tenant_id=$1', [id])).rows[0].database_name as string
      return { id, customer, database }
    }
    const lifecycle = { post_trial_supported: true, excess_supported: true, storage_bytes: 10, over_limit_storage_bytes: 0, branches: [] }
    /** One collector pass in which only the given workspace answers, holding the given AI values. */
    async function observe(target: { id: string; database: string }, held: Record<string, number>) {
      const lines: string[] = []
      const result = await collectUsage(pool, { runner: async ({ tenant_id, database }) => tenant_id === target.id ? ok(database, { features: held, ...lifecycle }) as never : null,
        now: () => NOW, limit: 1000, log: line => lines.push(line) })
      return { result, lines: lines.filter(line => line.includes(target.id)) }
    }
    const pushes = async (id: string) => (await pool.query("SELECT state,payload->'authority'->'entitlement'->'features' AS features FROM shared_jobs WHERE control_tenant_id=$1", [id])).rows
    const flags = async (id: string) => (await pool.query('SELECT post_trial_supported,excess_supported FROM tenants WHERE id=$1', [id])).rows[0]
    const seenIn = async (options: { limit: number }) => {
      const seen: string[] = []
      await collectUsage(pool, { runner: async ({ tenant_id }) => { seen.push(tenant_id); throw Error('x') }, now: () => NOW, limit: options.limit, log: () => {} })
      return seen
    }

    it('has its AI balance swept: one correction however often the same values are observed, and nothing billing reads is written', async () => {
      const t = await unbilled()
      const live = await liveAiFeatures(pool, t.customer)
      const stale = { ...live, 'ai.balance.granted': 7 }
      const before = await flags(t.id)
      const first = await observe(t, stale)
      expect(first.lines).toEqual([expect.stringContaining('ai.balance.granted')])
      expect(first.result.recorded).toBe(0)
      await observe(t, stale)
      expect(await pushes(t.id)).toEqual([{ state: 'queued', features: { 'tasks.enabled': true, ...live } }])
      expect(await count(t.id)).toBe(0)
      expect(await flags(t.id)).toEqual(before)
      expect((await pool.query('SELECT 1 FROM subscriptions WHERE tenant_id=$1 OR customer_id=$2', [t.id, t.customer])).rowCount).toBe(0)
    })

    it('queues nothing when it holds the live values', async () => {
      const t = await unbilled()
      expect((await observe(t, await liveAiFeatures(pool, t.customer))).lines).toEqual([])
      expect(await pushes(t.id)).toEqual([])
    })

    it('is observed under the rules of every other workspace: active, operational, bound, delivered, owned and not being deleted', async () => {
      const usable = await unbilled(), undelivered = await unbilled({ delivered: false }), unowned = await unbilled({ linked: false })
      const status = async (wanted: WantedStatus) => {
        const t = await unbilled()
        expect(await transaction(pool, client => writeSourceStatus(client, 'billing_source', t.id, wanted))).toBe(true)
        return t
      }
      const suspended = await status({ status: 'suspended', reason: 'non_payment' }), ended = await status({ status: 'ended' })
      const changed = async (sql: string) => { const t = await unbilled(); await pool.query(sql, [t.id]); return t }
      const off = await changed('UPDATE tenants SET operations_enabled=false WHERE id=$1')
      const deleting = await changed("UPDATE tenants SET status='deleting' WHERE id=$1")
      const disabled = await changed('UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=$1')
      const seen = await seenIn({ limit: 1000 })
      expect(seen).toContain(usable.id)
      for (const t of [undelivered, unowned, suspended, ended, off, deleting, disabled]) expect(seen).not.toContain(t.id)
    })

    it('takes its turn with the billed workspaces, the least recently attempted first', async () => {
      await pool.query('DELETE FROM usage_collection_attempts')
      const billed = await tenant(), unbilledOld = await unbilled(), billedOld = await tenant(), unbilledNew = await unbilled()
      await pool.query(`INSERT INTO usage_collection_attempts(tenant_id,attempted_at) SELECT control_tenant_id,now() FROM shared_registry_bindings`)
      for (const [t, hours] of [[unbilledOld, 4], [billedOld, 3], [unbilledNew, 2], [billed, 1]] as const)
        await pool.query("UPDATE usage_collection_attempts SET attempted_at=now()-make_interval(hours => $2) WHERE tenant_id=$1", [t.id, hours])
      expect(await seenIn({ limit: 1 })).toEqual([unbilledOld.id])
      expect(await seenIn({ limit: 3 })).toEqual([billedOld.id, unbilledNew.id, billed.id])
    })

    it('records no usage for a workspace that only the stray billing subscription of another customer names', async () => {
      const id = await seedTenant(pool, 'billing'), owner = randomUUID(), other = randomUUID(), subscription = randomUUID(), revision = randomUUID(), release = randomUUID()
      await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Owner',$2),($3,'Other',NULL)", [owner, id, other])
      await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [subscription, other, id])
      await pool.query("INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,'{}'::jsonb,$3)", [revision, subscription, randomUUID()])
      await insertRelease(pool, { id: release, tenantId: id, source: 'billing', revisionId: revision,
        entitlement: { modules: ['liwan_core'], features: {}, digest: '1'.repeat(64), compiler_version: 1 } })
      await markApplied(pool, release)
      await pool.query('UPDATE subscriptions SET applied_revision_id=$2,revision=1 WHERE id=$1', [subscription, revision])
      const seen: string[] = []
      await collectUsage(pool, { runner: async ({ tenant_id, database }) => { seen.push(tenant_id); return ok(database) as never }, now: () => NOW, limit: 1000, log: () => {} })
      expect(seen).toContain(id)
      expect(await count(id)).toBe(0)
    })
  })
})
