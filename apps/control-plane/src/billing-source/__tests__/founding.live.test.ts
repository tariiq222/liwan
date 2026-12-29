import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import type { Pool } from 'pg'
import { url } from '../../__tests__/commercial-helpers.js'
import { heldAt, waitsForLock } from '../../__tests__/helpers/lock-race.js'
import { onFoundedWorkspaceDelivered } from '../../commercial/invitations.js'
import type { Config } from '../../config.js'
import type { SubscriptionSnapshot } from '../../events/catalogue.js'
import { foundingDigest } from '../../shared/founding-payload.js'
import { generatedWorkspaceSlug } from '../../shared/onboarding.js'
import { SourceError } from '../client.js'
import { handOver } from '../handover.js'
import { billingSourceReleaseSink } from '../release-sink.js'
import { createBillingSourceRunner } from '../runner.js'
import { foundingHarness, nextId, stoppingPool, TEAM, type FoundingHarness } from './founding-support.js'
import { MAPPING, seedTenant, snapshotOf } from './support.js'

const suite = url ? describe : describe.skip
const PNG = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3])
const ONE = { customers: 1, onboardings: 1, tenants: 1, states: 1, bindings: 1, routes: 1, jobs: 1 }
const NONE = { customers: 0, onboardings: 0, tenants: 0, states: 0, bindings: 0, routes: 0, jobs: 0 }

suite('billing source: founding a workspace', () => {
  let h: FoundingHarness
  beforeAll(async () => { h = await foundingHarness('founding') })
  beforeEach(async () => {
    await h.settle()
    await h.switchOn(true)
    h.logged.length = 0
    h.source.getLogo.mockReset().mockRejectedValue(new SourceError('http_404'))
  })
  afterAll(async () => { await h?.close() })

  const tenantOf = async (id: number): Promise<string | null> => (await h.row(id)).control_tenant_id
  const withLogo = (): Partial<SubscriptionSnapshot> => ({ company_profile: { ...snapshotOf({}).company_profile, logo_url: 'https://liwan.example.com/logo' } })
  /** The pool, held before a statement of a transaction; what is read outside one goes on. */
  const held = (statement: string) => {
    const { held: on, reached, release } = heldAt(h.pool, statement)
    return { on: { connect: on.connect, query: h.pool.query.bind(h.pool) } as unknown as Pool, reached, release }
  }

  it('reserves the customer, the tenant, the frozen payload, the binding and the state, and queues one job', async () => {
    h.source.getLogo.mockResolvedValue({ contentType: 'image/png', bytes: PNG })
    const slug = `s${nextId()}`
    const snapshot = await h.stored({ ...withLogo(), workspace_slug: slug.toUpperCase() })
    await h.pass()
    const tenantId = (await tenantOf(snapshot.id))!
    const onboarding = await h.onboarding(tenantId)
    expect(onboarding).toMatchObject({ request_id: tenantId, stage: 'queued', admin_name: 'First admin', admin_login: snapshot.admin.login, host: `${slug}.founding.test`,
      founding: { supportAccount: TEAM, profile: { legalName: snapshot.company_profile.legal_name, city: snapshot.company_profile.address!.city }, logo: { contentType: 'image/png', dataBase64: PNG.toString('base64') } } })
    expect(onboarding.founding_sha256).toBe(foundingDigest(onboarding.founding))
    expect(await h.copies(snapshot.admin.login)).toEqual(ONE)
    const { rows } = await h.pool.query('SELECT c.name,c.admin_name,c.admin_login,c.enrollment_request_id,t.name AS tenant,e.source,e.status FROM customers c JOIN tenants t ON t.id=c.tenant_id JOIN entitlement_state e ON e.control_tenant_id=t.id WHERE t.id=$1', [tenantId])
    expect(rows).toEqual([{ name: snapshot.company_profile.name, admin_name: 'First admin', admin_login: snapshot.admin.login, enrollment_request_id: tenantId, tenant: snapshot.company_profile.name, source: 'billing_source', status: 'active' }])
    const audit = (await h.pool.query("SELECT * FROM audit_events WHERE action='tenant.billing_source_founding_reserved' AND subject=$1", [tenantId])).rows
    expect(audit).toEqual([expect.objectContaining({ actor: 'billing_source', metadata: { subscription_id: String(snapshot.id), mode: 'auto' } })])
    expect(await h.issues(snapshot.id)).toEqual({})
    for (const value of [snapshot.admin.login, snapshot.company_profile.name, snapshot.company_profile.phone!]) expect(JSON.stringify([h.logged, audit])).not.toContain(value)
  })

  it('generates the address of a customer who chose none', async () => {
    const { id } = await h.stored()
    await h.pass()
    const tenantId = (await tenantOf(id))!
    expect((await h.onboarding(tenantId)).host).toBe(`${generatedWorkspaceSlug(tenantId)}.founding.test`)
  })

  describe('creates nothing', () => {
    it('for a row by hand, suspended, ended, held, or seen by no pull, and nothing at all while founding is off', async () => {
      const byHand = await h.stored()
      await h.pool.query("UPDATE billing_source_subscriptions SET founding_mode='by_hand',hold='founding' WHERE subscription_id=$1", [byHand.id])
      const others = [byHand, await h.stored({ status: 'suspended' }), await h.stored({ status: 'ended' }), await h.stored({ admin: { name: 'A', login: 'wrong' } })]
      const event = h.snapshot()
      await h.apply(event, 'event')
      const before = await h.totals()
      await h.pass()
      expect(await h.totals()).toEqual(before)
      expect(await Promise.all([...others, event].map(({ id }) => tenantOf(id)))).toEqual([null, null, null, null, null])
      expect((await h.row(event.id)).hold).toBe('founding')
      const ready = await h.stored()
      await h.pass({ config: { ...h.config, founding: undefined } })
      expect(await tenantOf(ready.id)).toBeNull()
      // The pull that sees the event's row makes it one that may be founded.
      await h.settle()
      await h.switchOn(true)
      await h.pool.query("UPDATE billing_source_subscriptions SET founding_mode='auto' WHERE subscription_id=$1", [event.id])
      await h.apply(event)
      await h.pass()
      expect(await tenantOf(event.id)).not.toBeNull()
    })

    it('for rows stored before founding was switched on: the team adopts them', async () => {
      await h.switchOn(false)
      const old = await h.stored()
      await h.pass()
      await h.evaluate(old.id)
      await h.apply({ ...old, revision: 2 })
      await h.pass()
      expect(await tenantOf(old.id)).toBeNull()
      expect((await h.row(old.id)).hold).toBe('unbound')
    })

    it('from a snapshot that changed while the logo was fetched: the next pass founds the new one', async () => {
      const snapshot = await h.stored(withLogo())
      const login = `newer${snapshot.id}@example.test`
      h.source.getLogo.mockImplementationOnce(async () => { await h.apply({ ...snapshot, revision: 2, admin: { name: 'Newer', login } }); return { contentType: 'image/png', bytes: PNG } })
      const before = await h.totals()
      await h.pass()
      expect(await h.totals()).toEqual(before)
      await h.pass()
      expect(await h.copies(snapshot.admin.login)).toEqual(NONE)
      expect(await h.copies(login)).toEqual(ONE)
    })

    it('when the worker stops during the logo fetch, which reads as a skipped logo', async () => {
      const { id } = await h.stored(withLogo())
      const stop = new AbortController()
      h.source.getLogo.mockImplementationOnce(async () => { stop.abort(); throw new SourceError('timeout') })
      const before = await h.totals()
      await h.pass({ signal: stop.signal })
      expect(await h.totals()).toEqual(before)
      expect(await tenantOf(id)).toBeNull()
    })
  })

  describe('the logo', () => {
    it('that cannot be fetched is asked for once, named in the issue and logged by its class; the workspace is founded without it', async () => {
      const snapshot = await h.stored(withLogo())
      await h.pass()
      await h.pass()
      expect(h.source.getLogo).toHaveBeenCalledTimes(1)
      const tenantId = (await tenantOf(snapshot.id))!
      expect((await h.onboarding(tenantId)).founding).not.toHaveProperty('logo')
      expect(await h.issues(snapshot.id)).toEqual({ founding_skipped: { fields: 'logo' } })
      expect(h.logged).toEqual([`billing source founding of subscription ${snapshot.id}: logo skipped (http_404)`])
    })
    it('is fetched while no transaction is open', async () => {
      await h.stored(withLogo())
      let open: number | undefined
      h.source.getLogo.mockImplementationOnce(async () => {
        open = (await h.pool.query("SELECT count(*)::int AS n FROM pg_stat_activity WHERE datname=current_database() AND state='idle in transaction'")).rows[0].n
        throw new SourceError('http_404')
      })
      await h.pass()
      expect(open).toBe(0)
    })
  })

  describe('one at a time', () => {
    it('leaves the second waiting until the first is active, and does not count a failed one', async () => {
      const first = await h.stored(), second = await h.stored(), third = await h.stored()
      await h.pass()
      await h.pass()
      expect([await tenantOf(first.id), await tenantOf(second.id)]).toEqual([expect.any(String), null])
      const tenantId = (await tenantOf(first.id))!
      await h.build(tenantId)
      await h.pass()
      expect(await tenantOf(second.id)).toBeNull()
      await h.activate()
      await h.pass()
      const failed = (await tenantOf(second.id))!
      await h.pool.query("UPDATE shared_jobs SET state='needs_intervention' WHERE control_tenant_id=$1", [failed])
      await h.pass()
      expect(await tenantOf(third.id)).not.toBeNull()
    })

    it('goes on to the next customer when one cannot be reserved, and logs its code only', async () => {
      const broken = await h.stored(), next = await h.stored()
      // A refusal inside the reservation that no check foresees, whose message quotes the row.
      await h.pool.query(`CREATE FUNCTION refuse_broken() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.admin_login='${broken.admin.login}' THEN RAISE EXCEPTION 'refused %', NEW.admin_login; END IF; RETURN NEW; END $$`)
      await h.pool.query('CREATE TRIGGER refuse_broken BEFORE INSERT ON shared_onboardings FOR EACH ROW EXECUTE FUNCTION refuse_broken()')
      try { await h.pass() } finally { await h.pool.query('DROP FUNCTION refuse_broken CASCADE') }
      expect(await h.copies(broken.admin.login)).toEqual(NONE)
      expect(await h.copies(next.admin.login)).toEqual(ONE)
      expect(h.logged).toEqual([`billing source founding of subscription ${broken.id} failed: P0001`])
    })

    it('publishes the other reservations when one of them throws, and logs its code only', async () => {
      const off: Config = { ...h.config, tenantRegistryPath: '/nonexistent/registry.json' }
      const reserved: string[] = []
      for (let n = 0; n < 2; n++) {
        const { id } = await h.stored()
        await h.pass({ config: off })
        reserved.push((await tenantOf(id))!)
        // Two reservations without a job stand side by side only when the first was quarantined for a while.
        await h.pool.query("UPDATE shared_onboardings SET stage='needs_intervention' WHERE request_id=$1", [reserved[n]])
      }
      await h.pool.query("UPDATE shared_onboardings SET stage='reserved' WHERE request_id=ANY($1::uuid[])", [reserved])
      // The publication of the first throws out of its own handling, with a message that quotes a value.
      const query = async (sql: string, args?: unknown[]) => {
        if (sql.includes('FROM shared_onboardings o') && args?.[0] === reserved[0]) throw new Error('refused admin@example.test')
        return h.pool.query(sql, args)
      }
      h.logged.length = 0
      await h.pass({}, { connect: h.pool.connect.bind(h.pool), query } as unknown as Pool)
      expect((await h.onboarding(reserved[0]!)).job_id).toBeNull()
      expect((await h.onboarding(reserved[1]!)).job_id).not.toBeNull()
      expect(h.logged).toEqual([`billing source founding of workspace ${reserved[0]} is not queued: Error`])
    })
  })

  describe('a stop', () => {
    it('before any statement of the pass leaves nothing or all of the reservation; the next pass ends with one of everything and the same payload', async () => {
      let stops = 0, reservedAtStop = 0
      for (;; stops++) {
        await h.settle()
        const snapshot = await h.stored()
        const { on, state } = stoppingPool(h.pool, stops)
        await h.pass({}, on).catch((error: Error) => { if (error.message !== 'process_stopped') throw error })
        const before = await h.copies(snapshot.admin.login)
        const { customers, onboardings, tenants, states, bindings } = before
        expect([0, 5], `stop ${stops}`).toContain(customers + onboardings + tenants + states + bindings)
        if (!state.stopped) { expect(before).toEqual(ONE); break }
        const frozen = customers ? await h.onboarding((await tenantOf(snapshot.id))!) : undefined
        if (frozen) reservedAtStop++
        // What the source says now is another login: only a founding that had not been reserved may take it.
        const login = `later${snapshot.id}@example.test`
        await h.apply({ ...snapshot, revision: 2, admin: { name: 'Later', login } })
        await h.pass()
        expect(await h.copies(frozen ? snapshot.admin.login : login), `stop ${stops}`).toEqual(ONE)
        expect(await h.copies(frozen ? login : snapshot.admin.login), `stop ${stops}`).toEqual(NONE)
        if (frozen) expect(await h.onboarding(frozen.control_tenant_id)).toMatchObject({ founding: frozen.founding, founding_sha256: frozen.founding_sha256, host: frozen.host })
      }
      expect(stops).toBeGreaterThan(50)
      expect(reservedAtStop).toBeGreaterThan(20)
    }, 180_000)

    it('during the activation or the first delivery ends with one release and one invitation', async () => {
      const snapshot = await h.stored()
      await h.pass()
      const tenantId = (await tenantOf(snapshot.id))!
      await h.build(tenantId)
      const count = async (sql: string) => (await h.pool.query(sql, [tenantId])).rows[0].n as number
      const releases = () => count('SELECT count(*)::int AS n FROM entitlement_releases WHERE control_tenant_id=$1')
      const outbox = () => count("SELECT count(*)::int AS n FROM commercial_outbox WHERE kind='invitation.issue' AND aggregate_id=$1::text")
      // T4: the reconcile stops before each of its statements, until it has none left.
      let previousStop = ''
      for (let stops = 0; (await h.onboarding(tenantId)).stage !== 'active'; stops++) {
        await h.pool.query('UPDATE shared_onboardings SET recheck_after=NULL,recheck_failures=0 WHERE control_tenant_id=$1', [tenantId])
        const stopped = stoppingPool(h.pool, stops)
        await h.activate(stopped.on).catch(error => { if (!stopped.state.stopped) throw Error(`Recovery after injected stop ${stops - 1}: ${previousStop}`, { cause: error }) })
        previousStop = stopped.state.statement
        const { stage, founding } = await h.onboarding(tenantId)
        expect(founding === null, `stop ${stops}`).toBe(stage === 'active')
      }
      await h.evaluate(snapshot.id)
      await h.evaluate(snapshot.id)
      expect(await releases()).toBe(1)
      const releaseId = (await h.pool.query('SELECT id FROM entitlement_releases WHERE control_tenant_id=$1', [tenantId])).rows[0].id
      const applied = (on: Pool) => billingSourceReleaseSink.applied(on, { releaseId } as Parameters<typeof billingSourceReleaseSink.applied>[1])
      // T5: the delivery and its invitation are recorded together or not at all.
      for (let stops = 0; ; stops++) {
        const { on, state } = stoppingPool(h.pool, stops)
        await applied(on).catch(() => {})
        const delivered = (await h.pool.query('SELECT applied_at IS NOT NULL AS applied FROM entitlement_releases WHERE id=$1', [releaseId])).rows[0].applied
        expect(await outbox(), `stop ${stops}`).toBe(delivered ? 1 : 0)
        if (!state.stopped) break
      }
      await applied(h.pool)
      const invited = await onFoundedWorkspaceDelivered(h.pool, tenantId)
      expect(await onFoundedWorkspaceDelivered(h.pool, tenantId)).toBe(invited)
      expect([await outbox(), await count('SELECT count(*)::int AS n FROM admin_invitations WHERE tenant_id=$1')]).toEqual([1, 1])
      expect(await h.copies(snapshot.admin.login)).toEqual(ONE)
    }, 60_000)

    it('leaves a started founding that finishes after founding was switched off', async () => {
      const { id, admin } = await h.stored()
      await h.pass({ config: { ...h.config, tenantRegistryPath: '/nonexistent/registry.json' } })
      const tenantId = (await tenantOf(id))!
      expect((await h.onboarding(tenantId)).job_id).toBeNull()
      expect(h.logged).toEqual([`billing source founding of workspace ${tenantId} is not queued yet: ENOENT`])
      await h.pass({ config: { ...h.config, founding: undefined } })
      expect(await h.copies(admin.login)).toEqual(ONE)
    })
  })

  describe('at the same instant', () => {
    const adopt = async (id: number, tenantId: string, on: Pool = h.pool) => handOver(on, { tenantId, subscriptionId: String(id), actor: 'test', reason: 'founding test' }, h.ctx).then(() => 'adopted', (error: Error) => error.message)

    it('two workers on one row give one workspace', async () => {
      const waiting = await h.stored()
      const first = held('INSERT INTO entitlement_state')
      const running = h.pass({}, first.on)
      await first.reached
      await h.pass()
      expect(await h.copies(waiting.admin.login)).toEqual(NONE)
      first.release()
      await running
      expect(await h.copies(waiting.admin.login)).toEqual(ONE)
      for (let round = 0; round < 8; round++) {
        await h.settle()
        const { admin } = await h.stored()
        await Promise.all([h.pass(), h.pass(), h.pass()])
        expect(await h.copies(admin.login), `round ${round}`).toEqual(ONE)
      }
    }, 60_000)

    it('an adoption that comes during the reservation waits and is refused', async () => {
      const { id, admin } = await h.stored(), tenantId = await seedTenant(h.pool)
      const founding = held('INSERT INTO entitlement_state')
      const running = h.pass({}, founding.on)
      await founding.reached
      const adoption = adopt(id, tenantId)
      await waitsForLock(h.pool)
      founding.release()
      await running
      expect(await adoption).toBe('billing_source_handover_subscription_bound')
      expect(await h.copies(admin.login)).toEqual(ONE)
    })

    it('a founding that comes during the adoption waits and creates nothing', async () => {
      const { id, admin } = await h.stored(), tenantId = await seedTenant(h.pool)
      const adoption = held('UPDATE billing_source_subscriptions SET control_tenant_id')
      const adopting = adopt(id, tenantId, adoption.on)
      await adoption.reached
      const running = h.pass()
      await waitsForLock(h.pool)
      adoption.release()
      expect(await adopting).toBe('adopted')
      await running
      expect(await tenantOf(id)).toBe(tenantId)
      expect(await h.copies(admin.login)).toEqual(NONE)
      // Seen as bound under the lock, not refused halfway through a reservation.
      expect(h.logged).toEqual([])
    })

    it('either wins a free race, and there is one workspace', async () => {
      for (let round = 0; round < 10; round++) {
        await h.settle()
        const { id, admin } = await h.stored(), tenantId = await seedTenant(h.pool)
        const [outcome] = await Promise.all([adopt(id, tenantId), h.pass()])
        expect(await h.copies(admin.login), `round ${round}: ${outcome}`).toEqual(outcome === 'adopted' ? NONE : ONE)
        expect(await tenantOf(id) === tenantId, `round ${round}`).toBe(outcome === 'adopted')
      }
    }, 60_000)

    it('two subscriptions of one customer give one workspace, and the second waits for the team', async () => {
      const first = await h.stored(), second = await h.stored({ customer: first.customer })
      await h.pass()
      await h.settle()
      await h.pool.query("UPDATE billing_source_subscriptions SET founding_mode='auto' WHERE subscription_id=$1", [second.id])
      await h.pass()
      expect(await tenantOf(second.id)).toBeNull()
      await h.evaluate(second.id)
      expect(await h.issues(second.id)).toEqual({ founding_held: { code: 'customer_has_workspace' } })
    })
  })

  it('is run by the worker, which records on every pass whether founding is on', async () => {
    await h.switchOn(false)
    const billingSource = { sourceUrl: 'http://127.0.0.1:9', mapping: MAPPING, key: `liwan_sk_${'k'.repeat(43)}`, pullIntervalMs: 300_000, alertAfterMs: 1_800_000, invoicesFrom: new Date() }
    const since = async () => (await h.pool.query('SELECT founding_enabled_since AS since FROM control_plane_state')).rows[0].since
    const tick = async (config: Config) => {
      const runner = createBillingSourceRunner({ pool: h.pool, config: { ...config, billingSource }, signal: new AbortController().signal, log: message => { h.logged.push(message) } })
      runner.tick()
      await runner.idle()
    }
    expect(await since()).toBeNull()
    await tick(h.config)
    const first = await since()
    expect(first).toBeInstanceOf(Date)
    await tick(h.config)
    expect(await since()).toEqual(first)
    await tick({ ...h.config, founding: undefined })
    expect(await since()).toBeNull()
  })
})
