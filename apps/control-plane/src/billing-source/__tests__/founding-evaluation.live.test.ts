import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { url } from '../../__tests__/commercial-helpers.js'
import { sendVendorAlerts } from '../../commercial/vendor-alerts.js'
import { transaction } from '../../db.js'
import type { SubscriptionSnapshot } from '../../events/catalogue.js'
import { syncDelayedIssues } from '../delayed-issues.js'
import { runEvaluatePass } from '../evaluate-pass.js'
import { eraseSnapshot } from '../founding-state.js'
import { handOver } from '../handover.js'
import { billingSourceReleaseSink } from '../release-sink.js'
import { applySnapshot } from '../snapshot-store.js'
import { foundingHarness, nextId, TEAM, type FoundingHarness } from './founding-support.js'
import { seedTenant, snapshotOf } from './support.js'

const suite = url ? describe : describe.skip

suite('billing source: who may be founded, and what holds it', () => {
  let h: FoundingHarness
  beforeAll(async () => { h = await foundingHarness('foundeval') })
  beforeEach(async () => { await h.settle(); await h.switchOn(true) })
  afterAll(async () => { await h?.close() })

  const hold = async (id: number) => (await h.row(id)).hold
  /** A subscription whose workspace is reserved and queued. */
  async function founded(over: Partial<SubscriptionSnapshot> = {}) {
    const snapshot = await h.stored(over)
    await h.pass()
    const tenantId: string = (await h.row(snapshot.id)).control_tenant_id
    expect(tenantId).toEqual(expect.any(String))
    return { snapshot, tenantId }
  }
  async function active(over: Partial<SubscriptionSnapshot> = {}) {
    const workspace = await founded(over)
    await h.build(workspace.tenantId)
    await h.activate()
    return workspace
  }
  const quarantine = (tenantId: string) => h.pool.query("UPDATE shared_jobs SET state='needs_intervention' WHERE control_tenant_id=$1", [tenantId])
  const state = async (tenantId: string) => (await h.pool.query('SELECT status,suspension_reason FROM entitlement_state WHERE control_tenant_id=$1', [tenantId])).rows[0]
  const releases = async (tenantId: string) => (await h.pool.query('SELECT id FROM entitlement_releases WHERE control_tenant_id=$1 ORDER BY created_at', [tenantId])).rows as { id: string }[]
  const invitations = async (tenantId: string) => (await h.pool.query("SELECT payload FROM commercial_outbox WHERE kind='invitation.issue' AND aggregate_id=$1", [tenantId])).rows

  describe('the mode', () => {
    it('is stamped when the row is first stored, by whether founding is on then, and never again', async () => {
      await h.switchOn(false)
      const before = await h.stored()
      await h.switchOn(true)
      const during = await h.stored()
      const byEvent = h.snapshot()
      await h.apply(byEvent, 'event', h.apiCtx)
      for (const snapshot of [before, during]) await h.apply({ ...snapshot, revision: 2 })
      await h.switchOn(false)
      await h.apply({ ...during, revision: 3 })
      expect(await Promise.all([before, during, byEvent].map(async snapshot => (await h.row(snapshot.id)).founding_mode))).toEqual(['by_hand', 'auto', 'auto'])
    })

    it('keeps a row stored before the switch, one the team keeps, and every row while founding is off, as they were without it', async () => {
      const kept = await h.stored()
      await h.pool.query("UPDATE billing_source_subscriptions SET founding_mode='by_hand' WHERE subscription_id=$1", [kept.id])
      await h.evaluate(kept.id)
      await h.switchOn(false)
      const off = await h.stored()
      await h.pool.query("UPDATE billing_source_subscriptions SET founding_mode='auto' WHERE subscription_id=$1", [off.id])
      await h.evaluate(off.id)
      for (const { id } of [kept, off]) {
        expect(await hold(id)).toBe('unbound')
        expect(await h.writeback(id)).toEqual({ state: 'pending', reason: 'awaiting_workspace' })
        expect(await h.issues(id)).toEqual({})
      }
    })
  })

  describe('an unbound row', () => {
    it('waits as `founding` and tells Liwan the workspace is awaited; suspended or ended it is only unbound', async () => {
      const waiting = await h.stored({ status: 'founding' }), suspended = await h.stored({ status: 'suspended' }), ended = await h.stored({ status: 'ended' })
      expect(await Promise.all([waiting, suspended, ended].map(({ id }) => hold(id)))).toEqual(['founding', 'unbound', 'unbound'])
      expect(await h.writeback(waiting.id)).toEqual({ state: 'pending', reason: 'awaiting_workspace' })
    })

    const profile = (over: Partial<SubscriptionSnapshot['company_profile']>) => ({ company_profile: { ...snapshotOf({}).company_profile, logo_url: null, ...over } })
    /** Someone here with this administrator: a customer, and what it has. */
    async function customer(login: string, tenantId: string | null = null): Promise<string> {
      const id = randomUUID()
      await h.pool.query('INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,$2,$3,$4)', [id, 'Existing', tenantId, login])
      return id
    }
    async function order(customerId: string, over: { payment?: string; fulfillment?: string; cancelled?: boolean } = {}) {
      const subscription = randomUUID(), revision = randomUUID()
      await h.pool.query('INSERT INTO subscriptions(id,customer_id) VALUES($1,$2)', [subscription, customerId])
      await h.pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [revision, subscription, { entitlement: {} }, randomUUID()])
      await h.pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,cancelled,idempotency_key,request_digest,due_now_minor,currency,exponent)
        VALUES($1,$2,$3,'new',$4,$5,$6,$7,$8,$9,'d',100,'SAR',2)`, [randomUUID(), customerId, subscription, randomUUID(), revision, over.payment ?? 'awaiting_payment', over.fulfillment ?? 'not_started', over.cancelled ?? false, randomUUID()])
    }

    it.each<[string, () => Partial<SubscriptionSnapshot> | Promise<Partial<SubscriptionSnapshot>>]>([
      ['company_name_invalid', () => profile({ name: ' ' })],
      ['admin_login_invalid', () => ({ admin: { name: 'A', login: 'secret-login' } })],
      ['admin_login_invalid', () => ({ admin: { name: 'A', login: `${'a'.repeat(95)}@example.test` } })],
      ['admin_login_is_team', () => ({ admin: { name: 'A', login: 'Team@Liwan.test' } })],
      ['country_unsupported', () => profile({ address: { street: null, city: null, postal_code: null, country_code: 'AE' } })],
      ['workspace_slug_invalid', () => ({ workspace_slug: 'secret slug' })],
      ['workspace_slug_unavailable', async () => { const slug = `s${nextId()}`; await h.pool.query("INSERT INTO workspace_slugs(slug,state) VALUES($1,'retired')", [slug]); return { workspace_slug: slug } }],
      ['customer_has_workspace', async () => { const { snapshot } = await founded(); return { customer: snapshot.customer } }],
      ['customer_has_workspace', async () => { const login = `held${nextId()}@example.test`; await customer(login, await seedTenant(h.pool)); return { admin: { name: 'A', login: login.toUpperCase() } } }],
      ['customer_has_workspace', async () => { const login = `held${nextId()}@example.test`; await order(await customer(login)); return { admin: { name: 'A', login } } }],
    ])('is held by %s: the code alone reaches the issue and Liwan', async (code, over) => {
      const snapshot = await h.stored(await over())
      expect(await hold(snapshot.id)).toBe('founding_held')
      expect(await h.issues(snapshot.id)).toEqual({ founding_held: { code } })
      expect(await h.writeback(snapshot.id)).toEqual({ state: 'pending', reason: code })
      const before = await h.totals()
      await h.settle()
      await h.pool.query("UPDATE billing_source_subscriptions SET founding_mode='auto' WHERE subscription_id=$1", [snapshot.id])
      await h.pass()
      expect(await h.totals()).toEqual(before)
    })

    it('is held by catalog_missing while the newest release has no published catalog with the base tier', async () => {
      const snapshot = h.snapshot(), client = await h.pool.connect()
      try {
        // A published catalog never changes, so the test takes the base tier away in a transaction it rolls back.
        await client.query('BEGIN')
        await client.query('ALTER TABLE catalog_entries DISABLE TRIGGER USER')
        await client.query(`UPDATE catalog_entries SET solution=jsonb_set(solution,'{tiers,0,id}','"gone"')`)
        await applySnapshot(client, snapshot, 'pull', h.ctx)
        expect((await client.query('SELECT kind,detail FROM billing_source_issues WHERE subject=$1', [`subscription:${snapshot.id}`])).rows).toEqual([{ kind: 'founding_held', detail: { code: 'catalog_missing' } }])
      } finally { await client.query('ROLLBACK'); client.release() }
    })

    it('is not held by a workspace that ended or is being deleted, nor by an order that is over', async () => {
      const ended = `free${nextId()}@example.test`, deleted = `free${nextId()}@example.test`, over = `free${nextId()}@example.test`
      const tenant = await seedTenant(h.pool), old = await h.stored({ status: 'ended' })
      await h.pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [old.id, tenant])
      await customer(ended, tenant)
      const retired = await customer(deleted, await seedTenant(h.pool))
      await h.pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
        VALUES($1,$2,'deleting',now(),'test',now(),'test',now(),now(),now(),now(),'{}',$3,'not_cancellable','no_subscription')`, [randomUUID(), retired, 'a'.repeat(64)])
      await order(await customer(over), { cancelled: true })
      await order(await customer(over), { payment: 'refunded' })
      expect(await Promise.all([ended, deleted, over].map(async login => hold((await h.stored({ admin: { name: 'A', login } })).id)))).toEqual(['founding', 'founding', 'founding'])
      expect(await hold((await h.stored({ customer: old.customer })).id)).toBe('founding')
    })

    it('closes its issue and is founded once the seller corrects it', async () => {
      const snapshot = await h.stored({ admin: { name: 'A', login: 'wrong' } })
      const login = `right${snapshot.id}@example.test`
      await h.apply({ ...snapshot, revision: 2, admin: { name: 'A', login } })
      expect(await hold(snapshot.id)).toBe('founding')
      expect(await h.issues(snapshot.id)).toEqual({})
      expect(await h.writeback(snapshot.id)).toEqual({ state: 'pending', reason: 'awaiting_workspace' })
      await h.pass()
      expect(await h.copies(login)).toMatchObject({ customers: 1, jobs: 1 })
    })

    it('passes only the duplicate check once the team confirmed it', async () => {
      const { snapshot } = await founded()
      await h.settle()
      const second = await h.stored({ customer: snapshot.customer }), wrong = await h.stored({ customer: snapshot.customer, admin: { name: 'A', login: 'wrong' } })
      await h.pool.query("UPDATE billing_source_subscriptions SET founding_mode='confirmed' WHERE subscription_id=ANY($1::bigint[])", [[second.id, wrong.id]])
      for (const { id } of [second, wrong]) await h.evaluate(id)
      expect([await hold(second.id), await hold(wrong.id)]).toEqual(['founding', 'founding_held'])
      expect(await h.issues(wrong.id)).toEqual({ founding_held: { code: 'admin_login_invalid' } })
      await h.pass()
      expect((await h.row(second.id)).control_tenant_id).not.toBeNull()
    })

    it('is decided by the worker: another process, which does not know the team account, leaves a held row and its issue', async () => {
      const held = await h.stored({ admin: { name: 'A', login: TEAM.login } })
      await h.apply({ ...held, revision: 2 }, 'event', h.apiCtx)
      expect(await hold(held.id)).toBe('founding_held')
      expect(await h.issues(held.id)).toEqual({ founding_held: { code: 'admin_login_is_team' } })
      expect(await h.writeback(held.id)).toEqual({ state: 'pending', reason: 'admin_login_is_team' })
      const fresh = h.snapshot({ admin: { name: 'A', login: TEAM.login } })
      await h.apply(fresh, 'event', h.apiCtx)
      expect(await hold(fresh.id)).toBe('founding')
      await h.evaluate(fresh.id)
      expect(await hold(fresh.id)).toBe('founding_held')
    })

    it('opens no second, delayed issue for a hold that has its own; a row that waits too long does', async () => {
      const held = await h.stored({ admin: { name: 'A', login: 'wrong' } }), waiting = await h.stored()
      await h.pool.query("UPDATE billing_source_subscriptions SET held_since=now()-interval '2 hours' WHERE subscription_id=ANY($1::bigint[])", [[held.id, waiting.id]])
      await syncDelayedIssues(h.pool, { alertAfterMs: 60_000, now: new Date() })
      expect(Object.keys(await h.issues(held.id))).toEqual(['founding_held'])
      expect(await h.issues(waiting.id)).toEqual({ subscription_held: { hold: 'founding' } })
    })
  })

  describe('a workspace being built', () => {
    async function expectSourceRefused(tenantId: string) {
      await expect(h.build(tenantId)).rejects.toThrow('founding_execution_source_changed')
      await h.activate()
      expect((await h.pool.query('SELECT state,receipt FROM shared_jobs WHERE control_tenant_id=$1', [tenantId])).rows).toEqual([{ state: 'needs_intervention', receipt: null }])
      expect((await h.pool.query('SELECT enabled FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenantId])).rows).toEqual([{ enabled: false }])
      expect((await h.onboarding(tenantId)).stage).not.toBe('active')
      expect((await h.pool.query('SELECT job_id FROM billing_source_founding_executions WHERE control_tenant_id=$1', [tenantId])).rows).toEqual([])
      expect([await releases(tenantId), await invitations(tenantId)]).toEqual([[], []])
    }

    it('cannot start after the source suspends it, with no activation, release or invitation', async () => {
      const { snapshot, tenantId } = await founded()
      await h.apply({ ...snapshot, revision: 2, status: 'suspended' })
      expect(await hold(snapshot.id)).toBe('founding')
      expect(await state(tenantId)).toEqual({ status: 'active', suspension_reason: null })
      await expectSourceRefused(tenantId)
    })

    it('builds after the source resumes before admission, with one release and invitation across repeated evaluation', async () => {
      const { snapshot, tenantId } = await founded()
      await h.apply({ ...snapshot, revision: 2, status: 'suspended' })
      expect([await releases(tenantId), await invitations(tenantId)]).toEqual([[], []])
      await h.apply({ ...snapshot, revision: 3 })
      await h.build(tenantId)
      await h.activate()
      await h.evaluate(snapshot.id)
      await h.activate()
      await h.evaluate(snapshot.id)
      expect(await state(tenantId)).toEqual({ status: 'active', suspension_reason: null })
      expect(await releases(tenantId)).toHaveLength(1)
      const [release] = await releases(tenantId)
      await billingSourceReleaseSink.applied(h.pool, { releaseId: release!.id } as Parameters<typeof billingSourceReleaseSink.applied>[1])
      await billingSourceReleaseSink.applied(h.pool, { releaseId: release!.id } as Parameters<typeof billingSourceReleaseSink.applied>[1])
      expect(await invitations(tenantId)).toHaveLength(1)
    })

    it('cannot start after the source ends it, even while the reserved workspace still awaits its build', async () => {
      const { snapshot, tenantId } = await founded()
      await h.apply({ ...snapshot, revision: 2, status: 'ended' })
      expect([await hold(snapshot.id), (await state(tenantId)).status]).toEqual(['founding', 'active'])
      await expectSourceRefused(tenantId)
    })

    it('reports a quarantined build as failed, and goes on when the operator recovers it', async () => {
      const { snapshot, tenantId } = await founded()
      await quarantine(tenantId)
      await h.evaluate(snapshot.id)
      expect(await hold(snapshot.id)).toBe('founding_failed')
      expect(await h.issues(snapshot.id)).toHaveProperty('founding_failed')
      expect(await h.writeback(snapshot.id)).toEqual({ state: 'failed', reason: 'founding_failed' })
      await h.pool.query("UPDATE shared_jobs SET state='queued' WHERE control_tenant_id=$1", [tenantId])
      await h.evaluate(snapshot.id)
      expect([await hold(snapshot.id), await h.issues(snapshot.id)]).toEqual(['founding', {}])
      expect(await h.writeback(snapshot.id)).toEqual({ state: 'pending', reason: 'awaiting_workspace' })
    })

    it('closes the open failure when the subscription ends, and refuses a queued recovery without activating it', async () => {
      const { snapshot, tenantId } = await founded()
      await quarantine(tenantId)
      await h.evaluate(snapshot.id)
      expect(await h.issues(snapshot.id)).toHaveProperty('founding_failed')
      await h.apply({ ...snapshot, revision: 2, status: 'ended' })
      expect([await hold(snapshot.id), await h.issues(snapshot.id)]).toEqual(['founding_failed', {}])
      const pass = () => runEvaluatePass(h.pool, { ctx: h.ctx, log: () => {} })
      await pass()
      expect(await h.issues(snapshot.id)).toEqual({})
      await h.pool.query("UPDATE shared_jobs SET state='queued' WHERE control_tenant_id=$1", [tenantId])
      await expectSourceRefused(tenantId)
      await pass()
      expect([await hold(snapshot.id), await h.issues(snapshot.id)]).toEqual(['founding_failed', {}])
    })
  })

  describe('a workspace being deleted', () => {
    /** A founded workspace that runs, with a deletion request in this state. */
    async function requested(request: 'requested' | 'confirmed' | 'due' | 'deleting' | 'deleted') {
      const { snapshot, tenantId } = await active()
      await h.evaluate(snapshot.id)
      const customer = (await h.pool.query('SELECT id FROM customers WHERE tenant_id=$1', [tenantId])).rows[0].id
      const past = request !== 'requested', stopped = request === 'deleting' || request === 'deleted', gone = request === 'deleted'
      await h.pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,renewal_outcome,renewal_refusal,deleting_at,plan,plan_digest,committed_at,deleted_at)
        VALUES($1,$2,$3,now(),'test',$4,$5,$4,$6,$6,$7,$8,$9,$10,$11,$12,$12)`, [randomUUID(), customer, request, past ? new Date() : null, past ? 'test' : null, stopped || request === 'due' ? new Date() : null,
        past ? 'not_cancellable' : null, past ? 'no_subscription' : null, stopped ? new Date() : null, stopped ? '{}' : null, stopped ? 'a'.repeat(64) : null, gone ? new Date() : null])
      return { snapshot, tenantId, customer }
    }
    const alertAfterAnHour = async (id: number) => {
      await h.pool.query("UPDATE billing_source_subscriptions SET held_since=now()-interval '1 hour' WHERE subscription_id=$1 AND hold IS NOT NULL", [id])
      await syncDelayedIssues(h.pool, { alertAfterMs: 60_000, now: new Date() })
    }

    it('and gone, is evaluated no more: its ended subscription leaves the pass, opens no issue and changes no status', async () => {
      const { snapshot, tenantId } = await requested('deleted')
      const written = await h.writeback(snapshot.id), queued = (await releases(tenantId)).length
      await h.evaluate(snapshot.id)
      await h.apply({ ...snapshot, revision: 2, status: 'ended' })
      await alertAfterAnHour(snapshot.id)
      expect([await hold(snapshot.id), await h.issues(snapshot.id), (await state(tenantId)).status]).toEqual([null, {}, 'active'])
      expect([await h.writeback(snapshot.id), (await releases(tenantId)).length]).toEqual([written, queued])
      const { evaluated_at } = await h.row(snapshot.id)
      await runEvaluatePass(h.pool, { ctx: h.ctx, log: () => {} })
      expect((await h.row(snapshot.id)).evaluated_at).toEqual(evaluated_at)
    })

    it('whose deletion is withdrawn at the last moment goes on, and ends', async () => {
      const { snapshot, tenantId, customer } = await requested('deleting')
      await h.apply({ ...snapshot, revision: 2, status: 'ended' })
      expect([await hold(snapshot.id), (await state(tenantId)).status]).toEqual(['tenant_unavailable', 'active'])
      await h.pool.query("UPDATE tenant_deletion_requests SET state='withdrawn',due_marked_at=NULL,withdrawn_at=now(),withdrawn_by='vendor',withdrawn_actor='test' WHERE customer_id=$1", [customer])
      await runEvaluatePass(h.pool, { ctx: h.ctx, log: () => {} })
      expect([await hold(snapshot.id), await state(tenantId)]).toEqual(['awaiting_status_push', { status: 'suspended', suspension_reason: 'non_payment' }])
    })

    it.each(['requested', 'confirmed', 'due'] as const)('only %s is evaluated like any other', async request => {
      const { snapshot, tenantId } = await requested(request)
      await h.apply({ ...snapshot, revision: 2, status: 'suspended' })
      expect((await state(tenantId)).status).toBe('suspended')
    })
  })

  describe('a change in Liwan after the reservation', () => {
    it('changes neither the workspace nor its payload, and names the fields until they agree again', async () => {
      const { snapshot, tenantId } = await founded()
      const frozen = await h.onboarding(tenantId)
      const changed = { ...snapshot, revision: 2, admin: { name: 'Other', login: 'other-secret@example.test' }, workspace_slug: 'other-address' }
      await h.apply(changed)
      expect(await h.issues(snapshot.id)).toEqual({ founding_changed: { fields: 'admin_login,workspace_slug' } })
      expect(await h.onboarding(tenantId)).toEqual(frozen)
      expect((await h.pool.query('SELECT admin_login FROM customers WHERE tenant_id=$1', [tenantId])).rows).toEqual([{ admin_login: snapshot.admin.login }])
      await h.evaluate(snapshot.id)
      expect(await h.issues(snapshot.id)).toHaveProperty('founding_changed')
      await h.apply({ ...snapshot, revision: 3, workspace_slug: frozen.host.split('.')[0].toUpperCase() })
      expect(await h.issues(snapshot.id)).toEqual({})
    })
    it('is said for no other tenant, and for no other field', async () => {
      const { snapshot } = await founded(), adopted = await h.stored()
      await handOver(h.pool, { tenantId: await seedTenant(h.pool), subscriptionId: String(adopted.id), actor: 'test', reason: 'founding test' }, h.ctx)
      await h.apply({ ...adopted, revision: 2, admin: { name: 'Other', login: 'other@example.test' } })
      await h.apply({ ...snapshot, revision: 2, company_profile: { ...snapshot.company_profile, phone: '+966500000009' } })
      expect(await h.issues(adopted.id)).not.toHaveProperty('founding_changed')
      expect(await h.issues(snapshot.id)).not.toHaveProperty('founding_changed')
    })
  })

  describe('the first delivery', () => {
    const applied = async (tenantId: string) => billingSourceReleaseSink.applied(h.pool, { releaseId: (await releases(tenantId)).at(-1)!.id } as Parameters<typeof billingSourceReleaseSink.applied>[1])

    it('of a founded workspace queues one invitation for the tenant, however often it is recorded, and one more issue, of its own, for what Odoo skipped', async () => {
      const { snapshot, tenantId } = await active({ company_profile: { ...snapshotOf({}).company_profile, logo_url: null, phone: 'bad\nphone' } })
      expect(await h.issues(snapshot.id)).toEqual({ founding_skipped: { fields: 'phone' } })
      const alert = () => sendVendorAlerts(h.pool, { now: new Date(), env: {}, log: () => {} })
      await alert()
      await h.evaluate(snapshot.id)
      expect(await invitations(tenantId)).toEqual([])
      await applied(tenantId)
      await applied(tenantId)
      await alert()
      expect(await invitations(tenantId)).toEqual([{ payload: { tenant_id: tenantId } }])
      expect(await h.issues(snapshot.id)).toEqual({ founding_skipped: { fields: 'phone' } })
      const odoo = (await h.pool.query('SELECT kind,detail,opened_at FROM billing_source_issues WHERE subject=$1', [`subscription:${snapshot.id}:odoo`])).rows
      expect(odoo).toEqual([{ kind: 'founding_skipped', detail: { fields: 'taxNumber' }, opened_at: expect.any(Date) }])
      const told = (await h.pool.query("SELECT payload FROM commercial_outbox WHERE kind='vendor.alert' AND payload::text LIKE $1 ORDER BY created_at,id", [`%subscription:${snapshot.id}%`])).rows.map(({ payload }) => JSON.stringify(payload))
      expect(told.filter(text => text.includes('founding_skipped')).map(text => text.includes(':odoo'))).toEqual([false, true])
      expect(told.at(-1)).toMatch(/إلا الأنواع .*founding_skipped فتبقى مفتوحة/)
      expect(await h.writeback(snapshot.id)).toEqual({ state: 'delivered', workspace_url: `https://${(await h.onboarding(tenantId)).host}` })
    })
    it('of an adopted workspace queues none', async () => {
      const adopted = await h.stored(), tenantId = await seedTenant(h.pool)
      await handOver(h.pool, { tenantId, subscriptionId: String(adopted.id), actor: 'test', reason: 'founding test' }, h.ctx)
      await applied(tenantId)
      expect((await h.writeback(adopted.id)).state).toBe('delivered')
      expect(await invitations(tenantId)).toEqual([])
    })
  })

  describe('an erased row', () => {
    const erase = (tenantId: string) => transaction(h.pool, client => eraseSnapshot(client, tenantId))
    const stored = async (id: number) => (await h.row(id)).snapshot as SubscriptionSnapshot

    it('loses the personal values and stays erased: the next pull neither restores them nor conflicts', async () => {
      const { snapshot, tenantId } = await active({ workspace_slug: `e${nextId()}` })
      await erase(tenantId)
      const { erased_at } = await h.row(snapshot.id)
      expect(erased_at).toBeInstanceOf(Date)
      await h.apply(snapshot)
      await h.apply({ ...snapshot, revision: 2, status: 'ended' })
      const row = await h.row(snapshot.id)
      expect([row.revision, row.status, row.customer_ref]).toEqual([2, 'ended', null])
      for (const value of [snapshot.admin.login, snapshot.company_profile.name, snapshot.workspace_slug!, snapshot.customer.external_ref!]) expect(JSON.stringify(row.snapshot)).not.toContain(value)
      expect(await h.issues(snapshot.id)).not.toHaveProperty('revision_conflict')
      expect(await h.issues(snapshot.id)).not.toHaveProperty('founding_changed')
      await erase(tenantId)
      expect((await h.row(snapshot.id)).erased_at).toEqual(erased_at)
    })
    it('is the only one: another row and a tenant without a subscription are left', async () => {
      const other = await h.stored()
      await erase(await seedTenant(h.pool))
      expect(await stored(other.id)).toEqual(other)
      expect((await h.row(other.id)).erased_at).toBeNull()
    })
  })
})
