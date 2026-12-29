import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Pool, type QueryResult } from 'pg'
import { createRelease } from '../commercial/catalog-releases.js'
import { migrate } from '../db.js'
import { MAPPING, NO_PRODUCTS, snapshotOf } from '../billing-source/__tests__/support.js'
import { seedSubscription } from '../billing-source/__tests__/source-support.js'
import { seedTenant } from '../billing-source/__tests__/support.js'
import { setup } from './commercial-helpers.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { billingSourceActivate } from '../admin-cli/billing-source-activate.js'
import type { Config } from '../config.js'
import { runAdminCli } from './helpers/admin-cli.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
let runtimeUrl = ''
const mappingPath = join(mkdtempSync(join(tmpdir(), 'liwan-cli-mapping-')), 'mapping.json')
const sourceEnv = { LIWAN_BILLING_SOURCE_MAPPING: mappingPath, LIWAN_SOURCE_URL: 'https://liwan-source.example.test', LIWAN_BILLING_SOURCE_KEY: `liwan_sk_${'A'.repeat(43)}` }
const runCli = (args: string[], env: Record<string, string | undefined> = sourceEnv) => runAdminCli(args, { databaseUrl: runtimeUrl, installationId: 'cli-billing-source-test', env })

const suite = url ? describe : describe.skip
suite('admin CLI billing-source commands (requires CONTROL_TEST_DATABASE_URL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  let counter = 0
  const nextId = () => Date.now() * 10 + ++counter
  const iso = (days: number) => new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10)

  beforeAll(async () => {
    await migrate(pool)
    runtimeUrl = await roleUrl(url!, RUNTIME_ROLE)
    writeFileSync(mappingPath, JSON.stringify(MAPPING))
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'cli billing source tests' }, NO_PRODUCTS)
  })
  afterAll(async () => { await pool.end() })

  const audits = async (subject: string) => (await pool.query('SELECT actor,action,reason,metadata FROM audit_events WHERE subject=$1 ORDER BY created_at', [subject])).rows
  const totalAudits = async () => (await pool.query('SELECT count(*)::int AS count FROM audit_events')).rows[0].count as number
  const sourceOfTenant = async (tenant: string) => (await pool.query('SELECT source FROM entitlement_state WHERE control_tenant_id=$1', [tenant])).rows[0].source as string
  const activations = async (subscription: number) => (await pool.query("SELECT id,actor,reason,valid_until::text AS valid_until,end_cause,ended_by FROM billing_source_activations WHERE subscription_id=$1 AND kind='manual' ORDER BY created_at", [subscription])).rows

  describe('billing-source-adopt', () => {
    it('hands the workspace over, audits once as the operator, and is a no-op the second time', async () => {
      const tenant = await seedTenant(pool, 'manual'), id = nextId()
      await seedSubscription(pool, { id })
      const first = await runCli(['billing-source-adopt', tenant, String(id), '--reason', 'move to the Liwan instance', '--operator', 'alice'])
      expect(first.stderr).toBe(''); expect(first.code).toBe(0)
      expect(first.stdout).toBe(`adopted tenant ${tenant} subscription ${id} (from manual)\n`)
      expect(await sourceOfTenant(tenant)).toBe('billing_source')
      expect((await pool.query('SELECT control_tenant_id FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].control_tenant_id).toBe(tenant)
      expect((await pool.query('SELECT from_source,to_source,actor,reason FROM entitlement_source_switches WHERE control_tenant_id=$1', [tenant])).rows)
        .toEqual([{ from_source: 'manual', to_source: 'billing_source', actor: 'cli:alice', reason: 'move to the Liwan instance' }])
      expect(await audits(tenant)).toEqual([{ actor: 'cli:alice', action: 'tenant.billing_source_adopted', reason: 'move to the Liwan instance', metadata: { subscription_id: String(id), from_source: 'manual' } }])

      const again = await runCli(['billing-source-adopt', tenant, String(id), '--reason', 'move to the Liwan instance', '--operator', 'alice'])
      expect(again.code).toBe(0); expect(again.stdout).toBe(`already adopted: tenant ${tenant} subscription ${id}\n`)
      expect(await audits(tenant)).toHaveLength(1)
    }, 90_000)

    it('--dry-run runs handOver\'s checks and writes nothing', async () => {
      const tenant = await seedTenant(pool, 'manual'), id = nextId()
      await seedSubscription(pool, { id })
      const before = await totalAudits()
      const dry = await runCli(['billing-source-adopt', tenant, String(id), '--reason', 'move to the Liwan instance', '--operator', 'alice', '--dry-run'])
      expect(dry.stderr).toBe(''); expect(dry.code).toBe(0)
      expect(dry.stdout).toBe(`dry run: would adopt tenant ${tenant} subscription ${id} (from manual)\n`)
      expect(await sourceOfTenant(tenant)).toBe('manual')
      expect((await pool.query('SELECT control_tenant_id FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].control_tenant_id).toBeNull()
      expect((await pool.query('SELECT count(*)::int AS n FROM entitlement_source_switches WHERE control_tenant_id=$1', [tenant])).rows[0].n).toBe(0)
      expect(await totalAudits()).toBe(before)
      // A refusal of handOver is a refusal of the dry run too.
      const ended = nextId()
      await seedSubscription(pool, { id: ended, status: 'ended' })
      const refused = await runCli(['billing-source-adopt', tenant, String(ended), '--reason', 'move to the Liwan instance', '--operator', 'alice', '--dry-run'])
      expect(refused.code).toBe(1); expect(refused.stderr).toBe('billing_source_handover_subscription_ended\n')
    }, 90_000)

    it('refuses a workspace handed over to its own host, on a dry run too, and writes nothing', async () => {
      const tenant = await seedTenant(pool, 'manual'), id = nextId()
      await seedSubscription(pool, { id })
      await pool.query("UPDATE tenants SET hosting_model='dedicated_managed' WHERE id=$1", [tenant])
      const before = await totalAudits()
      for (const rest of [[], ['--dry-run']]) expect(await runCli(['billing-source-adopt', tenant, String(id), '--reason', 'move to the Liwan instance', '--operator', 'alice', ...rest]))
        .toEqual({ code: 1, stdout: '', stderr: 'tenant_hosted_elsewhere\n' })
      expect(await sourceOfTenant(tenant)).toBe('manual')
      expect((await pool.query('SELECT control_tenant_id FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].control_tenant_id).toBeNull()
      expect((await pool.query('SELECT 1 FROM entitlement_source_switches WHERE control_tenant_id=$1', [tenant])).rowCount).toBe(0)
      expect(await totalAudits()).toBe(before)
    }, 90_000)

    it('fails on a wrong id, an unconfigured source or a refused handover and writes nothing', async () => {
      const tenant = await seedTenant(pool, 'manual'), id = nextId(), ended = nextId()
      await seedSubscription(pool, { id }); await seedSubscription(pool, { id: ended, status: 'ended' })
      const before = await totalAudits()
      const run = (...positional: string[]) => runCli(['billing-source-adopt', ...positional, '--reason', 'move to the Liwan instance', '--operator', 'alice'])
      expect((await run('not-a-uuid', String(id))).stderr).toBe('UUID required\n')
      expect((await run(tenant, '0')).stderr).toBe('Liwan subscription id (a positive integer) required\n')
      expect((await run(randomUUID(), String(id))).stderr).toBe('tenant not found\n')
      expect((await run(tenant, String(nextId()))).stderr).toBe('billing_source_handover_snapshot_missing\n')
      expect((await run(tenant, String(ended))).stderr).toBe('billing_source_handover_subscription_ended\n')
      const off = await runCli(['billing-source-adopt', tenant, String(id), '--reason', 'move to the Liwan instance', '--operator', 'alice'], {})
      expect(off.code).toBe(1); expect(off.stderr).toBe('billing_source_unavailable: LIWAN_BILLING_SOURCE_MAPPING is not configured\n')
      expect(await sourceOfTenant(tenant)).toBe('manual')
      expect(await totalAudits()).toBe(before)
    }, 120_000)
  })

  describe('billing-source-founding', () => {
    const founding = (id: number, ...more: string[]) => runCli(['billing-source-founding', String(id), '--reason', 'the customer wants a second workspace', '--operator', 'alice', ...more])
    const modeOf = async (id: number) => (await pool.query('SELECT founding_mode FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0].founding_mode as string
    const audit = (mode: string) => ({ actor: 'cli:alice', action: 'subscription.billing_source_founding_mode_changed', reason: 'the customer wants a second workspace', metadata: { mode } })

    it('confirms a row and keeps it by hand again, each with one audit row, and is a no-op the second time', async () => {
      const id = nextId()
      await seedSubscription(pool, { id })
      expect(await founding(id, '--confirm')).toEqual({ code: 0, stderr: '', stdout: `set founding mode confirmed on subscription ${id}\n` })
      expect(await modeOf(id)).toBe('confirmed')
      expect(await founding(id, '--confirm')).toEqual({ code: 0, stderr: '', stdout: `already set: founding mode confirmed on subscription ${id}\n` })
      expect(await audits(String(id))).toEqual([audit('confirmed')])
      expect((await founding(id, '--by-hand')).stdout).toBe(`set founding mode by_hand on subscription ${id}\n`)
      expect(await modeOf(id)).toBe('by_hand')
      expect(await audits(String(id))).toEqual([audit('confirmed'), audit('by_hand')])
    }, 90_000)

    it('--dry-run runs the same checks and writes nothing', async () => {
      const id = nextId(), before = await totalAudits()
      await seedSubscription(pool, { id })
      expect(await founding(id, '--confirm', '--dry-run')).toEqual({ code: 0, stderr: '', stdout: `dry run: would set founding mode confirmed on subscription ${id}\n` })
      expect((await founding(nextId(), '--confirm', '--dry-run')).stderr).toBe('billing_source_founding_subscription_missing\n')
      expect(await modeOf(id)).toBe('by_hand')
      expect(await totalAudits()).toBe(before)
    }, 60_000)

    it('refuses a bound, an ended and an unknown subscription, a missing or double choice and an unconfigured source, and writes nothing', async () => {
      const id = nextId(), bound = nextId(), ended = nextId()
      await seedSubscription(pool, { id }); await seedSubscription(pool, { id: bound, tenantId: await seedTenant(pool) }); await seedSubscription(pool, { id: ended, status: 'ended' })
      const before = await totalAudits()
      for (const flag of ['--confirm', '--by-hand']) expect(await founding(bound, flag)).toEqual({ code: 1, stdout: '', stderr: 'billing_source_founding_subscription_bound\n' })
      expect((await founding(ended, '--confirm')).stderr).toBe('billing_source_founding_subscription_ended\n')
      expect((await founding(nextId(), '--confirm')).stderr).toBe('billing_source_founding_subscription_missing\n')
      expect((await founding(id)).stderr).toBe('exactly one of --confirm, --by-hand, --retry or --stop-retry required\n')
      expect((await founding(id, '--confirm', '--by-hand')).stderr).toBe('exactly one of --confirm, --by-hand, --retry or --stop-retry required\n')
      const off = await runCli(['billing-source-founding', String(id), '--confirm', '--reason', 'the customer wants a second workspace', '--operator', 'alice'], {})
      expect(off.code).toBe(1); expect(off.stderr).toBe('billing_source_unavailable: LIWAN_BILLING_SOURCE_MAPPING is not configured\n')
      for (const subscription of [id, bound, ended]) expect(await modeOf(subscription)).toBe('by_hand')
      expect(await totalAudits()).toBe(before)
    }, 150_000)
  })

  describe('billing-source-activate and billing-source-deactivate', () => {
    const activate = (id: number, validUntil: string, ...more: string[]) =>
      runCli(['billing-source-activate', String(id), '--valid-until', validUntil, '--reason', 'customer paid by transfer', '--operator', 'alice', ...more])
    const deactivate = (activation: string, ...more: string[]) => runCli(['billing-source-deactivate', activation, '--reason', 'transfer bounced', '--operator', 'bob', ...more])

    it('activates a suspended subscription once, replaces it with a new date, and revokes it, each with one audit row', async () => {
      const id = nextId(), until = iso(10), later = iso(20)
      await seedSubscription(pool, { id, status: 'suspended' })
      const first = await activate(id, until)
      expect(first.stderr).toBe(''); expect(first.code).toBe(0)
      expect(first.stdout).toBe(`activated subscription ${id} until ${until}\n`)
      expect(await activations(id)).toMatchObject([{ actor: 'cli:alice', reason: 'customer paid by transfer', valid_until: until, end_cause: null }])
      expect(await audits(String(id))).toEqual([{ actor: 'cli:alice', action: 'subscription.billing_source_activated', reason: 'customer paid by transfer', metadata: { valid_until: until } }])

      const again = await activate(id, until)
      expect(again.code).toBe(0); expect(again.stdout).toBe(`already activated: subscription ${id} until ${until}\n`)
      expect(await activations(id)).toHaveLength(1); expect(await audits(String(id))).toHaveLength(1)

      const moved = await activate(id, later)
      expect(moved.code).toBe(0); expect(moved.stdout).toBe(`activated subscription ${id} until ${later}\n`)
      const [old, live] = await activations(id)
      expect(old).toMatchObject({ end_cause: 'superseded', ended_by: 'cli:alice' })
      expect(live).toMatchObject({ valid_until: later, end_cause: null })
      expect(await audits(String(id))).toHaveLength(2)

      const revoked = await deactivate(live.id)
      expect(revoked.stderr).toBe(''); expect(revoked.code).toBe(0)
      expect(revoked.stdout).toBe(`revoked activation ${live.id} (subscription ${id})\n`)
      expect((await activations(id))[1]).toMatchObject({ end_cause: 'revoked', ended_by: 'cli:bob' })
      expect(await audits(live.id)).toEqual([{ actor: 'cli:bob', action: 'subscription.billing_source_deactivated', reason: 'transfer bounced', metadata: { subscription_id: String(id) } }])
      const repeat = await deactivate(live.id)
      expect(repeat.code).toBe(0); expect(repeat.stdout).toBe(`already revoked: activation ${live.id}\n`)
      expect(await audits(live.id)).toHaveLength(1)
    }, 150_000)

    it('--dry-run validates and writes nothing', async () => {
      const id = nextId(), until = iso(10)
      await seedSubscription(pool, { id, status: 'suspended' })
      const before = await totalAudits()
      const dry = await activate(id, until, '--dry-run')
      expect(dry.stderr).toBe(''); expect(dry.code).toBe(0)
      expect(dry.stdout).toBe(`dry run: would activate subscription ${id} until ${until}\n`)
      expect(await activations(id)).toEqual([])
      const past = await activate(id, '2020-01-01', '--dry-run')
      expect(past.code).toBe(1); expect(past.stderr).toBe('activation_valid_until_past\n')
      await activate(id, until)
      const [live] = await activations(id)
      const total = await totalAudits()
      const dryRevoke = await deactivate(live.id, '--dry-run')
      expect(dryRevoke.code).toBe(0); expect(dryRevoke.stdout).toBe(`dry run: would revoke activation ${live.id} (subscription ${id})\n`)
      expect((await activations(id))[0]).toMatchObject({ end_cause: null })
      expect(total).toBe(before + 1)
      expect(await totalAudits()).toBe(total)
    }, 150_000)

    it('keeps no audit row when another operator activated first: the command fails and the transaction rolls back', async () => {
      const id = nextId(), until = iso(10)
      await seedSubscription(pool, { id })
      // The command read the subscription as suspended; by the time it writes, the source already keeps it active.
      let served = false
      const stalePool = new Proxy(pool, {
        get(target, property) {
          if (property === 'query') return (text: string, values?: unknown[]): Promise<Pick<QueryResult, 'rows' | 'rowCount'>> => {
            if (!served && /FROM billing_source_subscriptions WHERE subscription_id/.test(text)) { served = true; return Promise.resolve({ rows: [{ snapshot: snapshotOf({ id, status: 'suspended' }) }], rowCount: 1 }) }
            return target.query(text, values)
          }
          const value = Reflect.get(target, property)
          return typeof value === 'function' ? value.bind(target) : value
        },
      })
      const before = await totalAudits()
      const args = [String(id), '--valid-until', until, '--reason', 'customer paid by transfer', '--operator', 'alice']
      await expect(billingSourceActivate({ pool: stalePool, config: { billingSource: { mapping: MAPPING } } as Config, out: () => {} }, args))
        .rejects.toThrow('subscription became active meanwhile; nothing was activated')
      expect(served).toBe(true)
      expect(await activations(id)).toEqual([])
      expect(await totalAudits()).toBe(before)
    }, 60_000)

    it('refuses wrong ids, a bad date, an ended subscription and an unconfigured source, and writes nothing', async () => {
      const id = nextId(), ended = nextId(), active = nextId()
      await seedSubscription(pool, { id, status: 'suspended' }); await seedSubscription(pool, { id: ended, status: 'ended' }); await seedSubscription(pool, { id: active })
      const before = await totalAudits()
      expect((await activate(nextId(), iso(5))).stderr).toBe('billing_source_subscription_missing\n')
      expect((await activate(ended, iso(5))).stderr).toBe('activation_subscription_ended\n')
      expect((await activate(id, '2027-02-30')).stderr).toBe('activation_valid_until_invalid\n')
      expect((await runCli(['billing-source-activate', String(id), '--reason', 'customer paid by transfer', '--operator', 'alice'])).stderr).toBe('--valid-until <YYYY-MM-DD> required\n')
      expect((await runCli(['billing-source-activate', 'abc', '--valid-until', iso(5), '--reason', 'customer paid by transfer', '--operator', 'alice'])).stderr).toBe('Liwan subscription id (a positive integer) required\n')
      const keptActive = await activate(active, iso(5))
      expect(keptActive.code).toBe(0); expect(keptActive.stdout).toBe(`already active: subscription ${active} is kept active by the source\n`)
      expect((await deactivate(randomUUID())).stderr).toBe('activation_not_found\n')
      expect((await deactivate('nope')).stderr).toBe('UUID required\n')
      const off = await runCli(['billing-source-deactivate', randomUUID(), '--reason', 'transfer bounced', '--operator', 'bob'], {})
      expect(off.code).toBe(1); expect(off.stderr).toBe('billing_source_unavailable: LIWAN_BILLING_SOURCE_MAPPING is not configured\n')
      for (const subscription of [id, ended, active]) expect(await activations(subscription)).toEqual([])
      expect(await totalAudits()).toBe(before)
    }, 200_000)
  })
})
