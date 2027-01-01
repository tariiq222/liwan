import { createHash, randomUUID } from 'node:crypto'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { createRelease } from '../../commercial/catalog-releases.js'
import { url, setup } from '../../__tests__/commercial-helpers.js'
import { transaction } from '../../db.js'
import { recordStatusPushed } from '../../entitlements/lifecycle.js'
import { switchSource } from '../../entitlements/source.js'
import { insertRelease, markApplied } from '../../entitlements/store.js'
import type { SubscriptionSnapshot } from '../../events/catalogue.js'
import { EventRejected } from '../../events/handler.js'
import { activateManually, revokeActivation } from '../activation.js'
import { evaluateSubscription, MAX_DELIVERY_ATTEMPTS } from '../evaluate.js'
import type { BillingSourceContext, BillingSourceMapping } from '../mapping.js'
import { applySnapshot } from '../snapshot-store.js'
import { MAPPING, NO_PRODUCTS, seedTenant, snapshotOf } from './support.js'

const suite = url ? describe : describe.skip
const DAY_MS = 86_400_000

suite('billing source: snapshots, lifecycle and releases', () => {
  const pool = new Pool({ connectionString: url })
  let mapping: BillingSourceMapping = MAPPING
  let clock = new Date()
  const ctx = (): BillingSourceContext => ({ mapping, now: () => clock })
  let counter = 0
  let solution: Awaited<ReturnType<typeof setup>>['solution']
  const nextId = () => Date.now() * 10 + ++counter

  beforeAll(async () => {
    const catalog = await setup(pool)
    solution = catalog.solution
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: catalog.version, reason: 'billing source tests' }, NO_PRODUCTS)
  })
  beforeEach(async () => { await watermark('NULL') })
  afterAll(async () => { await pool.end() })

  const apply = (snapshot: SubscriptionSnapshot, origin: 'event' | 'pull' = 'event') => transaction(pool, client => applySnapshot(client, snapshot, origin, ctx()))
  const evaluate = (id: number) => transaction(pool, client => evaluateSubscription(client, String(id), ctx()))
  const bind = (id: number, tenantId: string) => pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [id, tenantId])
  const row = async (id: number) => (await pool.query('SELECT revision,status,hold,control_tenant_id FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0]
  const state = async (tenantId: string) => (await pool.query('SELECT status,suspension_reason,ended_at FROM entitlement_state WHERE control_tenant_id=$1', [tenantId])).rows[0]
  const releases = async (tenantId: string) => (await pool.query('SELECT id,source,authorized,entitlement FROM entitlement_releases WHERE control_tenant_id=$1 ORDER BY created_at,id', [tenantId])).rows
  const jobs = async (tenantId: string) => (await pool.query('SELECT state FROM shared_jobs WHERE control_tenant_id=$1 ORDER BY created_at', [tenantId])).rows
  const openIssues = async (kind: string) => (await pool.query('SELECT subject,detail FROM billing_source_issues WHERE kind=$1 AND resolved_at IS NULL', [kind])).rows
  const issueOf = async (id: number) => (await openIssues('subscription_held')).find(issue => issue.subject === `subscription:${id}`)
  /** A pass that returned every stored row at its revision, and started after all of them were stored. */
  const confirmRows = () => pool.query('UPDATE billing_source_subscriptions SET pull_seen_revision=revision')
  const watermarkAfterStored = async () => {
    await pool.query("UPDATE billing_source_pull_state SET last_success_started_at=clock_timestamp()+interval '10 days' WHERE feed='subscriptions'")
    await confirmRows()
  }
  const watermark = (sql: string) => pool.query(`UPDATE billing_source_pull_state SET last_success_started_at=${sql} WHERE feed='subscriptions'`)

  /** A bound tenant with a first active snapshot applied and delivered to the queue. */
  async function active(over: Partial<SubscriptionSnapshot> = {}) {
    const id = nextId()
    const tenantId = await seedTenant(pool)
    await apply(snapshotOf({ id, revision: 1, status: 'active', delivery_state: 'pending', ...over }))
    await bind(id, tenantId)
    await evaluate(id)
    return { id, tenantId }
  }

  /** The tenant confirmed its newest release: the job is done and the release applied, as the engine records it. */
  async function deliver(id: number, tenantId: string) {
    const newest = (await releases(tenantId)).at(-1)!
    await pool.query("UPDATE shared_jobs SET state='verified' WHERE control_tenant_id=$1 AND state='queued'", [tenantId])
    await transaction(pool, client => markApplied(client, newest.id))
    await evaluate(id)
    expect(await row(id)).toMatchObject({ hold: null })
    return newest
  }

  it('holds an unbound subscription and tells Liwan the workspace is awaited', async () => {
    const id = nextId()
    expect(await apply(snapshotOf({ id, revision: 1 }))).toBe('stored')
    expect(await row(id)).toMatchObject({ revision: 1, hold: 'unbound', control_tenant_id: null })
    const writeback = (await pool.query("SELECT body::text AS body FROM billing_source_writebacks WHERE subscription_id=$1 AND kind='delivery'", [id])).rows[0]
    expect(writeback.body).toContain('awaiting_workspace')
  })

  it('authors one release for a bound subscription from its mapped lines, granting every line of the snapshot', async () => {
    clock = new Date('2029-01-01T00:00:00Z')
    const { id, tenantId } = await active({ lines: [{ product_code: 'APP-CRM', quantity: 5, free_until: null }, { product_code: 'APP-HELPDESK', quantity: 5, free_until: '2027-01-31' }, { product_code: 'USERS-EXTRA', quantity: 2, free_until: null }] })
    const [release, ...rest] = await releases(tenantId)
    expect(rest).toEqual([])
    expect(release).toMatchObject({ source: 'billing_source', authorized: true })
    expect(release.entitlement.features).toMatchObject({ 'crm.enabled': true, 'appointments.enabled': true, 'users.limit': 7, 'storage.limit_mb': 10240 })
    expect(await jobs(tenantId)).toEqual([{ state: 'queued' }])
    expect(await row(id)).toMatchObject({ hold: 'delivery_in_flight' })
    expect(await state(tenantId)).toMatchObject({ status: 'active' })
  })

  it('stores and evaluates a snapshot with a null portal URL unchanged', async () => {
    const id = nextId()
    expect(await apply(snapshotOf({ id, revision: 1, customer_portal_url: null }))).toBe('stored')
    const stored = (await pool.query('SELECT snapshot FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].snapshot
    expect(stored.customer_portal_url).toBeNull()
    await expect(evaluate(id)).resolves.not.toThrow()
    expect((await pool.query('SELECT snapshot FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].snapshot.customer_portal_url).toBeNull()
  })

  it('records the revision a pull saw: a pull stores it, an event does not, and a lower revision from the pull does not', async () => {
    const seen = async (id: number) => (await pool.query('SELECT pull_seen_revision AS seen FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].seen
    const fromEvent = nextId(), fromPull = nextId()
    await apply(snapshotOf({ id: fromEvent, revision: 1 }))
    await apply(snapshotOf({ id: fromPull, revision: 1 }), 'pull')
    expect([await seen(fromEvent), await seen(fromPull)]).toEqual([null, 1])
    await apply(snapshotOf({ id: fromEvent, revision: 2 }))
    expect(await seen(fromEvent)).toBeNull()
    await apply(snapshotOf({ id: fromEvent, revision: 1 }), 'pull')
    expect(await seen(fromEvent)).toBeNull()
    await apply(snapshotOf({ id: fromEvent, revision: 2 }), 'pull')
    expect(await seen(fromEvent)).toBe(2)
  })

  it('treats a replay as a no-op and reports two bodies of one revision', async () => {
    const { id, tenantId } = await active()
    const snapshot = snapshotOf({ id, revision: 1, status: 'active', delivery_state: 'pending' })
    expect(await apply(snapshot)).toBe('unchanged')
    expect(await releases(tenantId)).toHaveLength(1)
    expect(await jobs(tenantId)).toHaveLength(1)
    expect(await openIssues('revision_conflict')).not.toContainEqual(expect.objectContaining({ subject: `subscription:${id}` }))
    expect(await apply({ ...snapshot, cycle: 'monthly' })).toBe('unchanged')
    expect(await openIssues('revision_conflict')).toContainEqual(expect.objectContaining({ subject: `subscription:${id}` }))
    expect((await pool.query('SELECT snapshot->>\'cycle\' AS cycle FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].cycle).toBe('yearly')
  })

  describe('a second body of one revision', () => {
    const seen = async (id: number) => (await pool.query('SELECT pull_seen_revision AS seen FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].seen
    /** An active subscription whose suspension (revision 2) an event stored: it waits for a pull. */
    async function suspendedByEvent() {
      const subscription = await active()
      await apply(snapshotOf({ id: subscription.id, revision: 2, status: 'suspended', updated_at: '2026-12-22T08:00:00Z' }))
      expect(await row(subscription.id)).toMatchObject({ hold: 'awaiting_pull' })
      return subscription
    }

    it('confirms the stored revision when only updated_at moved: no conflict, the suspension applies', async () => {
      const { id, tenantId } = await suspendedByEvent()
      expect(await apply(snapshotOf({ id, revision: 2, status: 'suspended', updated_at: '2026-12-22T09:30:00Z' }), 'pull')).toBe('unchanged')
      expect(await seen(id)).toBe(2)
      expect(await state(tenantId)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
      expect(await openIssues('revision_conflict')).not.toContainEqual(expect.objectContaining({ subject: `subscription:${id}` }))
    })

    it('opens a conflict and confirms nothing when the status differs at the same revision', async () => {
      const { id, tenantId } = await suspendedByEvent()
      expect(await apply(snapshotOf({ id, revision: 2, status: 'active', updated_at: '2026-12-22T09:30:00Z' }), 'pull')).toBe('unchanged')
      expect(await seen(id)).toBeNull()
      expect(await state(tenantId)).toMatchObject({ status: 'active' })
      expect(await openIssues('revision_conflict')).toContainEqual(expect.objectContaining({ subject: `subscription:${id}` }))
    })

    it('opens a conflict but still confirms when another field differs and the status and coverage are the same', async () => {
      const { id, tenantId } = await suspendedByEvent()
      expect(await apply(snapshotOf({ id, revision: 2, status: 'suspended', cycle: 'monthly', updated_at: '2026-12-22T09:30:00Z' }), 'pull')).toBe('unchanged')
      expect(await seen(id)).toBe(2)
      expect(await state(tenantId)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
      expect(await openIssues('revision_conflict')).toContainEqual(expect.objectContaining({ subject: `subscription:${id}` }))
    })

    it('does not confirm when the coverage differs', async () => {
      const { id, tenantId } = await suspendedByEvent()
      await apply(snapshotOf({ id, revision: 2, status: 'suspended', covered_until: '2027-01-31', updated_at: '2026-12-22T09:30:00Z' }), 'pull')
      expect(await seen(id)).toBeNull()
      expect(await state(tenantId)).toMatchObject({ status: 'active' })
    })
  })

  it('ignores an older revision whatever the arrival order', async () => {
    const id = nextId()
    const tenantId = await seedTenant(pool)
    expect(await apply(snapshotOf({ id, revision: 2, status: 'active' }))).toBe('stored')
    await bind(id, tenantId)
    expect(await apply(snapshotOf({ id, revision: 1, status: 'suspended' }))).toBe('older')
    expect(await row(id)).toMatchObject({ revision: 2, status: 'active' })
    await evaluate(id)
    expect(await releases(tenantId)).toHaveLength(1)
  })

  it('reports a pull that went backwards and keeps the stored snapshot', async () => {
    const id = nextId()
    await apply(snapshotOf({ id, revision: 3, status: 'active' }))
    expect(await apply(snapshotOf({ id, revision: 2, status: 'active' }), 'pull')).toBe('older')
    expect(await openIssues('revision_regressed')).toContainEqual(expect.objectContaining({ subject: `subscription:${id}` }))
    expect((await row(id)).revision).toBe(3)
  })

  it('serialises an event and a pull of the same revision: one stored, no deadlock, one release', async () => {
    const id = nextId()
    const tenantId = await seedTenant(pool)
    await apply(snapshotOf({ id, revision: 1, status: 'active' }))
    await bind(id, tenantId)
    const next = snapshotOf({ id, revision: 2, status: 'active', delivery_state: 'pending' })
    const outcomes = await Promise.all([apply(next, 'event'), apply(next, 'pull')])
    expect(outcomes.sort()).toEqual(['stored', 'unchanged'])
    expect(await releases(tenantId)).toHaveLength(1)
    expect(await jobs(tenantId)).toHaveLength(1)
  })

  it.each([['yesterday', -1], ['tomorrow', 1]])('does not suspend before a pull returned the subscription at its revision (covered_until %s)', async (_label, offsetDays) => {
    const covered = new Date(Date.now() + offsetDays * DAY_MS).toISOString().slice(0, 10)
    const { id, tenantId } = await active()
    await watermark('NULL')
    await apply(snapshotOf({ id, revision: 2, status: 'suspended', covered_until: covered }))
    expect(await state(tenantId)).toMatchObject({ status: 'active' })
    expect(await row(id)).toMatchObject({ hold: 'awaiting_pull' })
    await watermark("(SELECT stored_at - interval '1 minute' FROM billing_source_subscriptions WHERE subscription_id=" + id + ')')
    await evaluate(id)
    expect(await state(tenantId)).toMatchObject({ status: 'active' })
    // An empty pass (a watermark after the snapshot, the row not returned) confirms nothing.
    await watermark("clock_timestamp() + interval '10 days'")
    await evaluate(id)
    expect(await state(tenantId)).toMatchObject({ status: 'active' })
    expect(await row(id)).toMatchObject({ hold: 'awaiting_pull' })
    // The pass that returns the row at its revision confirms the suspension.
    expect(await apply(snapshotOf({ id, revision: 2, status: 'suspended', covered_until: covered }), 'pull')).toBe('unchanged')
    expect(await state(tenantId)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
    expect(await row(id)).toMatchObject({ hold: null })
    expect((await releases(tenantId)).every(release => !release.authorized)).toBe(true)
  })

  it('resumes at once on a permissive snapshot and records the automatic activation', async () => {
    const { id, tenantId } = await active()
    await apply(snapshotOf({ id, revision: 2, status: 'suspended' }))
    await watermarkAfterStored()
    await evaluate(id)
    expect(await state(tenantId)).toMatchObject({ status: 'suspended' })
    await apply(snapshotOf({ id, revision: 3, status: 'active' }))
    expect(await state(tenantId)).toMatchObject({ status: 'active', suspension_reason: null })
    expect((await pool.query("SELECT revision FROM billing_source_activations WHERE subscription_id=$1 AND kind='automatic'", [id])).rows).toEqual([{ revision: 3 }])
  })

  it('ends in two steps, once Odoo confirmed the read-only status, and then refuses a reopening', async () => {
    const { id, tenantId } = await active()
    await apply(snapshotOf({ id, revision: 2, status: 'ended', renewal_date: null }))
    expect(await row(id)).toMatchObject({ hold: 'awaiting_pull' })
    await watermarkAfterStored()
    await evaluate(id)
    expect(await state(tenantId)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment', ended_at: null })
    expect(await row(id)).toMatchObject({ hold: 'awaiting_status_push' })
    await evaluate(id)
    expect(await state(tenantId)).toMatchObject({ status: 'suspended' })
    await transaction(pool, client => recordStatusPushed(client, tenantId, 'suspended', 'non_payment'))
    await evaluate(id)
    const ended = await state(tenantId)
    expect(ended).toMatchObject({ status: 'ended', suspension_reason: null })
    expect(ended.ended_at).toBeInstanceOf(Date)
    expect(await row(id)).toMatchObject({ hold: null })
    await expect(apply(snapshotOf({ id, revision: 3, status: 'active' }))).rejects.toEqual(new EventRejected('subscription_ended'))
    expect(await apply(snapshotOf({ id, revision: 3, status: 'active' }), 'pull')).toBe('unchanged')
    expect(await openIssues('ended_reopen_refused')).toContainEqual(expect.objectContaining({ subject: `subscription:${id}` }))
    expect(await row(id)).toMatchObject({ revision: 2, status: 'ended' })
  })

  it('holds an unmapped code without a release, and releases it once the mapping names the code', async () => {
    const code = `APP-NEW-${nextId()}`
    const { id, tenantId } = await active({ lines: [{ product_code: 'APP-CRM', quantity: 1, free_until: null }, { product_code: code, quantity: 1, free_until: null }] })
    expect(await releases(tenantId)).toEqual([])
    expect(await row(id)).toMatchObject({ hold: 'unmapped_code' })
    expect((await openIssues('unmapped_code')).filter(issue => issue.subject === `code:${code}`)).toHaveLength(1)
    await evaluate(id)
    expect((await openIssues('unmapped_code')).filter(issue => issue.subject === `code:${code}`)).toHaveLength(1)
    mapping = { ...MAPPING, products: { ...MAPPING.products, [code]: { kind: 'app', app: 'projects' } } }
    try {
      await evaluate(id)
      expect(await releases(tenantId)).toHaveLength(1)
      expect((await releases(tenantId))[0]!.entitlement.features).toMatchObject({ 'pmo.enabled': true })
      expect(await row(id)).toMatchObject({ hold: 'delivery_in_flight' })
      expect((await openIssues('unmapped_code')).filter(issue => issue.subject === `code:${code}`)).toEqual([])
    } finally { mapping = MAPPING }
  })

  it('holds a subscription the catalog refuses, with the refusal code in its issue', async () => {
    const code = `APP-BAD-${nextId()}`
    mapping = { ...MAPPING, products: { ...MAPPING.products, [code]: { kind: 'app', app: 'no_such_app' } } }
    try {
      const { id, tenantId } = await active({ lines: [{ product_code: code, quantity: 1, free_until: null }] })
      expect(await releases(tenantId)).toEqual([])
      expect(await row(id)).toMatchObject({ hold: 'compile_refused' })
      expect(await openIssues('subscription_held')).toContainEqual({ subject: `subscription:${id}`, detail: { hold: 'compile_refused', code: 'unknown_app' } })
      mapping = MAPPING
      await apply(snapshotOf({ id, revision: 2, status: 'active', lines: [{ product_code: 'APP-CRM', quantity: 1, free_until: null }] }))
      expect(await row(id)).toMatchObject({ hold: 'delivery_in_flight' })
      expect(await openIssues('subscription_held')).not.toContainEqual(expect.objectContaining({ subject: `subscription:${id}` }))
    } finally { mapping = MAPPING }
  })

  it("holds a subscription whose line carries another application's limit and frees it at the next revision", async () => {
    mapping = { ...MAPPING, products: { ...MAPPING.products, 'APP-INBOX': { kind: 'app', app: 'inbox' } } }
    try {
      const inbox = (limits?: Record<string, number>) => [{ product_code: 'APP-INBOX', quantity: 1, free_until: null, ...(limits ? { limits } : {}) }]
      const { id, tenantId } = await active({ lines: inbox({ 'inbox.channels': 2 }) })
      expect((await deliver(id, tenantId)).entitlement.features).toMatchObject({ 'inbox.enabled': true, 'inbox.channels': 2, 'inbox.messages_out': null })
      await apply(snapshotOf({ id, revision: 2, status: 'active', lines: inbox({ 'inbox.channels': 2, 'projects.max_projects': 5 }) }))
      expect(await row(id)).toMatchObject({ revision: 2, hold: 'compile_refused' })
      expect((await issueOf(id))!.detail).toEqual({ hold: 'compile_refused', code: 'limit_of_other_app', app: 'inbox', feature: 'projects.max_projects' })
      expect(await releases(tenantId)).toHaveLength(1)
      await apply(snapshotOf({ id, revision: 3, status: 'active', lines: inbox({ 'inbox.channels': 2 }) }))
      expect(await row(id)).toMatchObject({ revision: 3, hold: null })
      expect(await issueOf(id)).toBeUndefined()
      expect(await releases(tenantId)).toHaveLength(1)
    } finally { mapping = MAPPING }
  })

  it('stores snapshots of a tenant another source feeds and writes nothing for it', async () => {
    const id = nextId()
    const tenantId = await seedTenant(pool, 'manual')
    await apply(snapshotOf({ id, revision: 1, status: 'active' }))
    await bind(id, tenantId)
    await apply(snapshotOf({ id, revision: 2, status: 'suspended' }))
    await watermarkAfterStored()
    await evaluate(id)
    expect(await row(id)).toMatchObject({ revision: 2, hold: 'other_source' })
    expect(await releases(tenantId)).toEqual([])
    expect(await state(tenantId)).toMatchObject({ status: 'active' })
    expect(await jobs(tenantId)).toEqual([])
  })

  it('authors a new release when the lines change and retires the unapplied one', async () => {
    const { id, tenantId } = await active()
    await apply(snapshotOf({ id, revision: 2, status: 'active', lines: [{ product_code: 'APP-PEOPLE', quantity: 1, free_until: null }] }))
    const all = await releases(tenantId)
    expect(all.map(release => release.authorized)).toEqual([false, true])
    expect(all[1]!.entitlement.features).toMatchObject({ 'hr.enabled': true, 'crm.enabled': false })
    expect(await jobs(tenantId)).toEqual([{ state: 'failed' }, { state: 'queued' }])
  })

  it('adds the storage credited by paid packs to the storage limit as a new release', async () => {
    const { id, tenantId } = await active()
    await pool.query(`INSERT INTO billing_source_pack_credits(invoice_id,line_no,product_code,quantity,state,kind,amount,control_tenant_id,credited_at)
      VALUES($1,0,'STORAGE-PACK-10GB',1,'credited','storage',10240,$2,now())`, [nextId(), tenantId])
    await evaluate(id)
    const all = await releases(tenantId)
    expect(all.map(release => release.authorized)).toEqual([false, true])
    expect(all.map(release => release.entitlement.features['storage.limit_mb'])).toEqual([10240, 20480])
  })

  describe('manual activation', () => {
    async function suspended() {
      const subscription = await active()
      await apply(snapshotOf({ id: subscription.id, revision: 2, status: 'suspended' }))
      await watermarkAfterStored()
      await evaluate(subscription.id)
      expect(await state(subscription.tenantId)).toMatchObject({ status: 'suspended' })
      return subscription
    }
    const in2Days = () => new Date(Date.now() + 2 * DAY_MS).toISOString().slice(0, 10)

    it('overrides a suspended status with actor and reason, and lapses through the gate at valid_until', async () => {
      clock = new Date()
      const { id, tenantId } = await suspended()
      const validUntil = in2Days()
      const result = await activateManually(pool, { subscriptionId: String(id), actor: 'ops@example.test', reason: 'agreed grace period', validUntil }, ctx())
      expect(result).toEqual({ activationId: expect.any(String) })
      expect(await state(tenantId)).toMatchObject({ status: 'active' })
      const record = (await pool.query("SELECT actor,reason,valid_until::text AS valid_until FROM billing_source_activations WHERE subscription_id=$1 AND kind='manual'", [id])).rows[0]
      expect(record).toEqual({ actor: 'ops@example.test', reason: 'agreed grace period', valid_until: validUntil })
      await confirmRows()
      clock = new Date(Date.now() + 4 * DAY_MS)
      await watermark("clock_timestamp() + interval '1 day'")
      await evaluate(id)
      expect(await state(tenantId)).toMatchObject({ status: 'active' })
      await watermark("clock_timestamp() + interval '10 days'")
      await evaluate(id)
      expect(await state(tenantId)).toMatchObject({ status: 'suspended' })
      expect((await pool.query("SELECT end_cause FROM billing_source_activations WHERE subscription_id=$1 AND kind='manual'", [id])).rows).toEqual([{ end_cause: 'lapsed' }])
      expect(await openIssues('activation_lapsed')).toContainEqual(expect.objectContaining({ subject: `subscription:${id}` }))
      clock = new Date()
    })

    it('is ended by a revocation, by a later active snapshot, and never overrides ended or active', async () => {
      clock = new Date()
      const { id, tenantId } = await suspended()
      const first = await activateManually(pool, { subscriptionId: String(id), actor: 'ops', reason: 'first grace', validUntil: in2Days() }, ctx())
      await revokeActivation(pool, { activationId: (first as { activationId: string }).activationId, actor: 'ops', reason: 'no longer needed' }, ctx())
      await watermarkAfterStored()
      await evaluate(id)
      expect(await state(tenantId)).toMatchObject({ status: 'suspended' })
      await activateManually(pool, { subscriptionId: String(id), actor: 'ops', reason: 'second grace', validUntil: in2Days() }, ctx())
      await apply(snapshotOf({ id, revision: 3, status: 'active' }))
      expect((await pool.query("SELECT end_cause FROM billing_source_activations WHERE subscription_id=$1 AND kind='manual' ORDER BY created_at", [id])).rows).toEqual([{ end_cause: 'revoked' }, { end_cause: 'superseded' }])
      expect(await activateManually(pool, { subscriptionId: String(id), actor: 'ops', reason: 'not needed', validUntil: in2Days() }, ctx())).toEqual({ already: 'active' })
      await apply(snapshotOf({ id, revision: 4, status: 'ended' }))
      await expect(activateManually(pool, { subscriptionId: String(id), actor: 'ops', reason: 'too late', validUntil: in2Days() }, ctx())).rejects.toThrow('activation_subscription_ended')
    })

    it('refuses an incomplete audit record, a past date and an unknown subscription', async () => {
      const { id } = await suspended()
      const base = { subscriptionId: String(id), actor: 'ops', reason: 'grace', validUntil: in2Days() }
      await expect(activateManually(pool, { ...base, actor: ' ' }, ctx())).rejects.toThrow('activation_actor_required')
      await expect(activateManually(pool, { ...base, reason: 'x' }, ctx())).rejects.toThrow('activation_reason_required')
      await expect(activateManually(pool, { ...base, validUntil: '2020-01-01' }, ctx())).rejects.toThrow('activation_valid_until_past')
      await expect(activateManually(pool, { ...base, validUntil: '2026-02-30' }, ctx())).rejects.toThrow('activation_valid_until_invalid')
      await expect(activateManually(pool, { ...base, subscriptionId: '1' }, ctx())).rejects.toThrow('billing_source_subscription_missing')
      await expect(revokeActivation(pool, { activationId: randomUUID(), actor: 'ops', reason: 'whatever' }, ctx())).rejects.toThrow('activation_not_found')
    })
  })

  describe('delivery retry cap', () => {
    /** The tenant refused the release before any write: its job is closed, as recovery does, and the next evaluation may author again. */
    const refuse = (tenantId: string) => pool.query(`UPDATE shared_jobs SET state='failed',journal='{"stage":"needs_intervention","error_code":"downgrade_below_usage","may_have_written":false}'
      WHERE control_tenant_id=$1 AND state IN ('queued','running','needs_intervention')`, [tenantId])
    const attempts = async (id: number) => (await pool.query('SELECT delivery_attempts AS n FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].n
    /** Past the 5, 15 and 60 minute waits, and before the day after which a capped retry is due. */
    const afterWaits = () => { clock = new Date(Date.now() + 2 * 3_600_000) }
    /** A day and an hour after the newest release was authored (a release is immutable, so the clock moves, not its age). */
    const afterADay = () => { clock = new Date(Date.now() + 25 * 3_600_000) }
    const failTheTenantFiveTimes = async (id: number, tenantId: string) => {
      for (let attempt = 1; attempt < MAX_DELIVERY_ATTEMPTS; attempt++) {
        await refuse(tenantId)
        await evaluate(id)
      }
      await refuse(tenantId)
      await evaluate(id)
    }

    it('stops authoring after five refused releases of one revision and starts again when the revision or the mapping changes', async () => {
      const { id, tenantId } = await active()
      afterWaits()
      for (let attempt = 1; attempt < MAX_DELIVERY_ATTEMPTS; attempt++) {
        await refuse(tenantId)
        await evaluate(id)
      }
      expect(await releases(tenantId)).toHaveLength(MAX_DELIVERY_ATTEMPTS)
      expect(await attempts(id)).toBe(MAX_DELIVERY_ATTEMPTS)
      await refuse(tenantId)
      await evaluate(id)
      await evaluate(id)
      expect(await releases(tenantId)).toHaveLength(MAX_DELIVERY_ATTEMPTS)
      expect(await row(id)).toMatchObject({ hold: 'delivery_failed' })
      expect(await openIssues('delivery_failed')).toContainEqual({ subject: `subscription:${id}`, detail: { attempts: MAX_DELIVERY_ATTEMPTS, code: 'downgrade_below_usage' } })
      // A new snapshot revision restarts the count.
      await apply(snapshotOf({ id, revision: 2, status: 'active' }))
      expect(await releases(tenantId)).toHaveLength(MAX_DELIVERY_ATTEMPTS + 1)
      expect(await attempts(id)).toBe(1)
      // So does another mapping, for the same revision.
      for (let attempt = 1; attempt < MAX_DELIVERY_ATTEMPTS; attempt++) {
        await refuse(tenantId)
        await evaluate(id)
      }
      await refuse(tenantId)
      await evaluate(id)
      expect(await releases(tenantId)).toHaveLength(MAX_DELIVERY_ATTEMPTS + MAX_DELIVERY_ATTEMPTS)
      mapping = { ...MAPPING, base: { ...MAPPING.base, users: MAPPING.base.users + 1 } }
      try {
        await evaluate(id)
        expect(await releases(tenantId)).toHaveLength(MAX_DELIVERY_ATTEMPTS + MAX_DELIVERY_ATTEMPTS + 1)
        expect(await attempts(id)).toBe(1)
      } finally { mapping = MAPPING }
    })

    /** Four releases the tenant refused, which is where the failure opens, and the detail of that issue. */
    async function refusedFourTimes() {
      const { id, tenantId } = await active()
      const issue = async () => (await openIssues('delivery_failed')).find(open => open.subject === `subscription:${id}`)?.detail
      afterWaits()
      for (let release = 1; release <= 4; release++) {
        expect(await issue()).toBeUndefined()
        await refuse(tenantId)
        await evaluate(id)
      }
      return { id, tenantId, issue }
    }

    it('says from the fourth refused release on why the tenant refused the last one', async () => {
      const { issue } = await refusedFourTimes()
      expect(await issue()).toEqual({ releases: 4, code: 'downgrade_below_usage' })
    })

    it('closes the failure the refused releases opened once the workspace has ended', async () => {
      const { id, tenantId, issue } = await refusedFourTimes()
      await refuse(tenantId)
      await apply(snapshotOf({ id, revision: 2, status: 'ended', renewal_date: null }))
      await watermarkAfterStored()
      await evaluate(id)
      expect(await issue()).toBeDefined()
      await recordStatusPushed(pool, tenantId, 'suspended', 'non_payment')
      await evaluate(id)
      expect(await state(tenantId)).toMatchObject({ status: 'ended' })
      expect(await issue()).toBeUndefined()
    })

    it('authors one more release a day after the cap, never more often', async () => {
      const { id, tenantId } = await active()
      afterWaits()
      await failTheTenantFiveTimes(id, tenantId)
      expect(await releases(tenantId)).toHaveLength(MAX_DELIVERY_ATTEMPTS)
      expect(await row(id)).toMatchObject({ hold: 'delivery_failed' })
      afterADay()
      await refuse(tenantId)
      await evaluate(id)
      expect(await releases(tenantId)).toHaveLength(MAX_DELIVERY_ATTEMPTS + 1)
      expect(await attempts(id)).toBe(MAX_DELIVERY_ATTEMPTS + 1)
      afterWaits()
      await refuse(tenantId)
      await evaluate(id)
      await evaluate(id)
      expect(await releases(tenantId)).toHaveLength(MAX_DELIVERY_ATTEMPTS + 1)
      expect(await row(id)).toMatchObject({ hold: 'delivery_failed' })
      afterADay()
      await evaluate(id)
      expect(await releases(tenantId)).toHaveLength(MAX_DELIVERY_ATTEMPTS + 2)
    })

    it('starts the count again when the compiled entitlement changes at the same revision and mapping', async () => {
      const { id, tenantId } = await active()
      afterWaits()
      await failTheTenantFiveTimes(id, tenantId)
      expect(await attempts(id)).toBe(MAX_DELIVERY_ATTEMPTS)
      await pool.query(`INSERT INTO billing_source_pack_credits(invoice_id,line_no,product_code,quantity,state,kind,amount,control_tenant_id,credited_at)
        VALUES($1,0,'STORAGE-PACK-10GB',1,'credited','storage',10240,$2,now())`, [nextId(), tenantId])
      await refuse(tenantId)
      await evaluate(id)
      expect(await releases(tenantId)).toHaveLength(MAX_DELIVERY_ATTEMPTS + 1)
      expect(await attempts(id)).toBe(1)
    })
  })

  // Last in the suite: it publishes a catalog of its own, which every later evaluation would compile against.
  describe('the modules chosen on a line', () => {
    const people = (options?: string[]) => [{ product_code: 'APP-PEOPLE', quantity: 1, free_until: null, ...(options ? { options } : {}) }]
    const crm = { product_code: 'APP-CRM', quantity: 1, free_until: null }
    const appliedOf = async (tenantId: string) => (await pool.query('SELECT applied_release_id AS id FROM entitlement_state WHERE control_tenant_id=$1', [tenantId])).rows[0].id
    /** A tenant that runs a delivered choice of the maps module alone. */
    async function delivered() {
      const subscription = await active({ lines: people(['fieldwork.maps']) })
      const release = await deliver(subscription.id, subscription.tenantId)
      expect(release.entitlement.features).toMatchObject({ 'hr.enabled': true, 'fieldwork.maps': true, 'fieldwork.routes': false })
      return { ...subscription, release }
    }

    beforeAll(async () => {
      const modular = structuredClone(solution)
      const peopleTier = modular.tiers.find(tier => tier.id === 'people')!
      peopleTier.features.push('boolean:fieldwork.maps', 'boolean:fieldwork.routes', 'boolean:fieldwork.live')
      Object.assign(peopleTier, { feature_modules: {
        'fieldwork.maps': { parent: 'hr.enabled' }, 'fieldwork.routes': { parent: 'hr.enabled' }, 'fieldwork.live': { parent: 'hr.enabled', requires: ['fieldwork.maps'] },
      } })
      const version = `modules-${randomUUID()}`
      await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)",
        [randomUUID(), version, modular, createHash('sha256').update(JSON.stringify(modular)).digest('hex')])
      await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'billing source modules' }, NO_PRODUCTS)
      clock = new Date()
    })

    it('are delivered, and a choice that cannot be granted is held with its fault in the issue', async () => {
      const { id, tenantId } = await active({ lines: people(['fieldwork.maps', 'fieldwork.live']) })
      const [release] = await releases(tenantId)
      expect(release.entitlement.features).toMatchObject({ 'hr.enabled': true, 'fieldwork.maps': true, 'fieldwork.live': true, 'fieldwork.routes': false })
      await apply(snapshotOf({ id, revision: 2, status: 'active', lines: people(['fieldwork.live']) }))
      expect(await row(id)).toMatchObject({ revision: 2, hold: 'compile_refused' })
      expect((await issueOf(id))!.detail).toEqual({ hold: 'compile_refused', code: 'module_requirement_missing', app: 'people', feature: 'fieldwork.live', needs: 'fieldwork.maps' })
      expect(await releases(tenantId)).toHaveLength(1)
    })

    it('stay as delivered when a later revision drops the key, until one carries it again', async () => {
      const { id, tenantId, release } = await delivered()
      await apply(snapshotOf({ id, revision: 2, status: 'active', lines: people() }))
      expect(await row(id)).toMatchObject({ revision: 2, hold: 'compile_refused' })
      expect((await issueOf(id))!.detail).toEqual({ hold: 'compile_refused', code: 'module_choice_withdrawn', app: 'people', feature: expect.stringMatching(/^fieldwork\.(routes|live)$/) })
      expect(await releases(tenantId)).toHaveLength(1)
      expect(await appliedOf(tenantId)).toBe(release.id)
      await apply(snapshotOf({ id, revision: 3, status: 'active', lines: people(['fieldwork.maps', 'fieldwork.routes']) }))
      expect(await row(id)).toMatchObject({ revision: 3, hold: 'delivery_in_flight' })
      expect(await issueOf(id)).toBeUndefined()
      expect((await releases(tenantId)).at(-1)!.entitlement.features).toMatchObject({ 'fieldwork.maps': true, 'fieldwork.routes': true, 'fieldwork.live': false })
    })

    it('do not hold back a suspension or a reactivation that comes without the key', async () => {
      const { id, tenantId, release } = await delivered()
      await apply(snapshotOf({ id, revision: 2, status: 'suspended', lines: people() }), 'pull')
      expect(await state(tenantId)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
      await apply(snapshotOf({ id, revision: 3, status: 'active', lines: people() }))
      expect(await state(tenantId)).toMatchObject({ status: 'active' })
      expect(await row(id)).toMatchObject({ revision: 3, hold: 'compile_refused' })
      expect(await releases(tenantId)).toHaveLength(1)
      expect(await appliedOf(tenantId)).toBe(release.id)
    })

    it('close with the application when its line is gone, without a hold; added again without the key it is whole', async () => {
      const { id, tenantId } = await delivered()
      await apply(snapshotOf({ id, revision: 2, status: 'active', lines: [crm] }))
      expect(await row(id)).toMatchObject({ hold: 'delivery_in_flight' })
      expect((await deliver(id, tenantId)).entitlement.features).toMatchObject({ 'crm.enabled': true, 'hr.enabled': false, 'fieldwork.maps': false })
      await apply(snapshotOf({ id, revision: 3, status: 'active', lines: [crm, ...people()] }))
      expect((await releases(tenantId)).at(-1)!.entitlement.features).toMatchObject({ 'hr.enabled': true, 'fieldwork.maps': true, 'fieldwork.routes': true })
    })

    it('leave no trace when they were never delivered: a revision without the key compiles whole', async () => {
      const { id, tenantId } = await active({ lines: people(['fieldwork.maps']) })
      await apply(snapshotOf({ id, revision: 2, status: 'active', lines: people() }))
      expect(await row(id)).toMatchObject({ hold: 'delivery_in_flight' })
      const all = await releases(tenantId)
      expect(all.map(release => release.authorized)).toEqual([false, true])
      expect(all[1]!.entitlement.features).toMatchObject({ 'fieldwork.maps': true, 'fieldwork.routes': true, 'fieldwork.live': true })
    })

    it('are not read from the applied release of another source', async () => {
      const { release } = await delivered()
      const id = nextId()
      const tenantId = await seedTenant(pool, 'manual')
      const manualId = randomUUID()
      await transaction(pool, async client => {
        await insertRelease(client, { id: manualId, tenantId, source: 'manual', revisionId: randomUUID(), entitlement: release.entitlement })
        await markApplied(client, manualId)
        await switchSource(client, { tenantId, to: 'billing_source', actor: 'test', reason: 'moved to the source' })
      })
      expect(await appliedOf(tenantId)).toBe(manualId)
      await apply(snapshotOf({ id, revision: 1, status: 'active', lines: people() }))
      await bind(id, tenantId)
      await evaluate(id)
      expect(await row(id)).toMatchObject({ hold: 'delivery_in_flight' })
      expect((await releases(tenantId)).at(-1)).toMatchObject({ source: 'billing_source', entitlement: { features: { 'fieldwork.maps': true, 'fieldwork.routes': true } } })
    })
  })
})
