import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { url } from '../../__tests__/commercial-helpers.js'
import type { SubscriptionSnapshot } from '../../events/catalogue.js'
import { SourceError } from '../client.js'
import { runPullPass } from '../pull.js'
import { createBillingSourceRunner } from '../runner.js'
import { foundingHarness, type FoundingHarness } from './founding-support.js'
import { MAPPING, seedTenant } from './support.js'

const suite = url ? describe : describe.skip

suite('billing source: what keeps founding from a wrong workspace', () => {
  let h: FoundingHarness
  beforeAll(async () => { h = await foundingHarness('foundguard') })
  beforeEach(async () => {
    await h.settle()
    await h.pool.query("UPDATE control_plane_state SET restored_at=NULL,founding_enabled_since=now()-interval '1 minute'")
    await pulled('now()')
  })
  afterAll(async () => { await h?.close() })

  const pulled = (at: string) => h.pool.query(`UPDATE billing_source_pull_state SET last_success_started_at=${at},cursor_at=NULL WHERE feed='subscriptions'`)
  const mode = async (id: number) => (await h.row(id)).founding_mode
  const tenantOf = async (id: number): Promise<string | null> => (await h.row(id)).control_tenant_id
  /** One pull whose only page holds these. */
  async function pull(...items: SubscriptionSnapshot[]) {
    h.source.pullPage.mockResolvedValueOnce({ items, total: items.length })
    return runPullPass(h.pool, { client: h.source, ctx: h.ctx, pullIntervalMs: 300_000 })
  }

  describe('a forged event at the true revision', () => {
    const forgeries: [string, (genuine: SubscriptionSnapshot) => SubscriptionSnapshot][] = [
      ['administrator', genuine => ({ ...genuine, admin: { name: 'Forger', login: `forger${genuine.id}@example.test` } })],
      ['company', genuine => ({ ...genuine, company_profile: { ...genuine.company_profile, name: 'Forged company' } })],
      ['address', genuine => ({ ...genuine, workspace_slug: `f${genuine.id}` })],
    ]
    describe.each(forgeries)('with another %s', (_name, forge) => {
      it.each(['before', 'after'])('that arrives %s the genuine event founds nothing by itself, and the workspace is founded for what the pull says', async order => {
        const genuine = h.snapshot({ status: 'founding' }), forged = forge(genuine)
        for (const snapshot of order === 'before' ? [forged, genuine] : [genuine, forged]) await h.apply(snapshot, 'event', h.apiCtx)
        await h.pass()
        expect(await tenantOf(genuine.id)).toBeNull()
        expect(await pull(genuine)).toMatchObject({ state: 'ok' })
        expect((await h.row(genuine.id)).snapshot).toEqual(genuine)
        expect(await h.issues(genuine.id)).toHaveProperty('revision_conflict')
        await h.pass()
        const { admin_login, host, founding } = await h.onboarding((await tenantOf(genuine.id))!)
        expect([admin_login, founding.profile.legalName]).toEqual([genuine.admin.login, genuine.company_profile.legal_name])
        expect(host).not.toContain(`f${genuine.id}`)
        expect((await h.pool.query('SELECT name FROM customers WHERE admin_login=$1', [genuine.admin.login])).rows).toEqual([{ name: genuine.company_profile.name }])
      })
    })

    it('that says the subscription ended does not shut the customer out', async () => {
      const genuine = h.snapshot()
      await h.apply({ ...genuine, status: 'ended' }, 'event', h.apiCtx)
      await pull(genuine)
      await h.pass()
      expect(await tenantOf(genuine.id)).not.toBeNull()
    })

    it('that ends the subscription at the next revision is undone by the pull once the source has passed it', async () => {
      const genuine = await h.stored()
      await h.pool.query("UPDATE billing_source_subscriptions SET founding_mode='auto' WHERE subscription_id=$1", [genuine.id])
      await h.apply({ ...genuine, revision: 2, status: 'ended' }, 'event', h.apiCtx)
      await pull(genuine)
      await h.pass()
      expect([await tenantOf(genuine.id), await h.issues(genuine.id)]).toEqual([null, expect.objectContaining({ revision_regressed: expect.anything() })])
      const next = { ...genuine, revision: 3 }
      await expect(h.apply(next, 'event', h.apiCtx)).rejects.toThrow('subscription_ended')
      expect(await pull(next)).toMatchObject({ state: 'ok', stored: 1 })
      await h.pass()
      expect((await h.onboarding((await tenantOf(genuine.id))!)).admin_login).toBe(genuine.admin.login)
      expect(await h.issues(genuine.id)).not.toHaveProperty('ended_reopen_refused')
    })

    it('leaves the stored body of a bound row, whose standing the pull still confirms', async () => {
      const bound = h.snapshot()
      await h.apply(bound, 'event')
      await h.pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [bound.id, await seedTenant(h.pool)])
      await pull({ ...bound, admin: { name: 'Other', login: 'other@example.test' } })
      const row = await h.row(bound.id)
      expect([row.snapshot, row.pull_seen_revision]).toEqual([bound, 1])
      expect(await h.issues(bound.id)).toHaveProperty('revision_conflict')
    })
  })

  describe('two quarantined foundings in a row', () => {
    const pause = async () => (await h.pool.query("SELECT kind,detail FROM billing_source_issues WHERE subject='founding:paused' AND resolved_at IS NULL")).rows
    const jobState = (tenantId: string, state: string) => h.pool.query('UPDATE shared_jobs SET state=$2 WHERE control_tenant_id=$1', [tenantId, state])
    async function failed(): Promise<string> {
      const { id } = await h.stored()
      await h.pass()
      const tenantId = (await tenantOf(id))!
      await jobState(tenantId, 'needs_intervention')
      return tenantId
    }

    it('stop the next one with one issue that names the pause, until founding was switched off and on', async () => {
      await failed()
      await h.pass()
      expect(await pause()).toEqual([])
      await failed()
      const waiting = await h.stored()
      await h.pass()
      await h.pass()
      expect(await tenantOf(waiting.id)).toBeNull()
      expect(await pause()).toEqual([{ kind: 'founding_failed', detail: { count: 2 } }])
      await h.pass({ config: { ...h.config, founding: undefined } })
      await h.pass()
      expect(await pause()).toEqual([])
      expect(await tenantOf(waiting.id)).not.toBeNull()
    })

    it('stop it only until one of them is recovered', async () => {
      await failed()
      const recovered = await failed(), waiting = await h.stored()
      await h.pass()
      expect(await tenantOf(waiting.id)).toBeNull()
      await jobState(recovered, 'queued')
      await h.build(recovered)
      await h.activate()
      await h.pass()
      expect([await pause(), await tenantOf(waiting.id)]).toEqual([[], expect.any(String)])
    })
  })

  it('asks for the pause again when it reserves: a second failure during the logo fetch stops the next customer too', async () => {
    const quarantine = () => h.pool.query("UPDATE shared_jobs SET state='needs_intervention' WHERE state='queued'")
    await h.stored()
    await h.pass()
    await quarantine()
    const logo = { company_profile: { ...h.snapshot().company_profile, logo_url: 'https://liwan.example.com/logo' } }
    const second = await h.stored(logo), third = await h.stored()
    // Another worker founds the second customer while this one still fetches its logo, and that build fails.
    h.source.getLogo.mockImplementationOnce(async () => { await h.pass(); await quarantine(); throw new SourceError('http_404') })
    await h.pass()
    expect([await tenantOf(second.id), await tenantOf(third.id)]).toEqual([expect.any(String), null])
  })

  describe('a restored control plane', () => {
    it('founds nothing, and marks nothing new, until founding was switched off and on and a whole pull has succeeded', async () => {
      const before = await h.stored()
      await h.pool.query('UPDATE control_plane_state SET restored_at=now()')
      const lost = h.snapshot()
      await pull(lost)
      await h.pass()
      expect(await Promise.all([before, lost].map(({ id }) => tenantOf(id)))).toEqual([null, null])
      expect(await mode(lost.id)).toBe('by_hand')
      await h.evaluate(before.id)
      expect((await h.row(before.id)).hold).toBe('unbound')
      // Off and on again: the row that was waiting goes on, the one the lost interval may have founded stays the team's.
      await h.pass({ config: { ...h.config, founding: undefined } })
      await h.pass()
      await h.evaluate(before.id)
      await h.pass()
      expect(await tenantOf(before.id)).not.toBeNull()
      expect([await tenantOf(lost.id), await mode((await h.stored()).id)]).toEqual([null, 'auto'])
    })

    it('leaves to the team what its first pull brings, also when founding was first switched on after the copy was taken', async () => {
      await h.pool.query("UPDATE control_plane_state SET restored_at=now(),founding_enabled_since=NULL")
      await pulled("now()-interval '1 day'")
      await h.pass()
      const lost = h.snapshot(), later = h.snapshot()
      await pull(lost)
      await pull(later)
      expect([await mode(lost.id), await mode(later.id)]).toEqual(['by_hand', 'auto'])
    })
  })

  describe('the first pull of all', () => {
    let instance: Server | undefined
    afterAll(() => { instance?.close() })

    it('brings what Liwan already had, for the team; an event before it is no different; what arrives later is founded', async () => {
      await pulled('NULL')
      const early = h.snapshot(), existing = h.snapshot(), later = h.snapshot()
      await h.apply(early, 'event')
      await pull(early, existing)
      await pull(later)
      expect(await Promise.all([early, existing, later].map(({ id }) => mode(id)))).toEqual(['by_hand', 'by_hand', 'auto'])
    })

    it('still counts when it brought nothing', async () => {
      await pulled('NULL')
      await pull()
      expect(await mode((await h.stored()).id)).toBe('auto')
    })

    it('does not count while an item of it cannot be read', async () => {
      await pulled('NULL')
      const readable = h.snapshot()
      h.source.pullPage.mockResolvedValueOnce({ items: [readable, { ...h.snapshot(), unknown: true }], total: 2 })
      expect(await runPullPass(h.pool, { client: h.source, ctx: h.ctx, pullIntervalMs: 300_000 })).toMatchObject({ state: 'failed' })
      expect(await mode((await h.stored()).id)).toBe('by_hand')
    })

    it('may store a row before, or after, the same tick of the worker records the switch: neither is founded', async () => {
      await h.switchOn(false)
      await pulled('NULL')
      const existing = [h.snapshot(), h.snapshot()]
      instance = createServer((request, response) => {
        const items = request.url!.startsWith('/api/v1/integration/subscriptions?') ? existing : []
        response.setHeader('content-type', 'application/json').end(JSON.stringify({ items, total: items.length }))
      })
      await new Promise<void>(resolve => { instance!.listen(0, '127.0.0.1', resolve) })
      const billingSource = { sourceUrl: `http://127.0.0.1:${(instance.address() as AddressInfo).port}`, mapping: MAPPING, key: `liwan_sk_${'k'.repeat(43)}`, pullIntervalMs: 300_000, alertAfterMs: 1_800_000, invoicesFrom: new Date() }
      const runner = createBillingSourceRunner({ pool: h.pool, config: { ...h.config, billingSource }, signal: new AbortController().signal, log: () => {} })
      runner.tick()
      await runner.idle()
      await h.pass()
      expect(await Promise.all(existing.map(async ({ id }) => [await mode(id), await tenantOf(id)]))).toEqual([['by_hand', null], ['by_hand', null]])
      // The two orders one after the other, whatever the tick happened to do.
      for (const order of ['pull first', 'switch first']) {
        await h.switchOn(false)
        await pulled('NULL')
        const one = h.snapshot()
        if (order === 'pull first') { await pull(one); await h.pass() } else { await h.pass(); await pull(one) }
        expect([order, await mode(one.id)]).toEqual([order, 'by_hand'])
      }
    })
  })
})
