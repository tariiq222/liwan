import { randomUUID } from 'node:crypto'
import { expect } from 'vitest'
import type { Pool } from 'pg'
import { transaction } from '../../db.js'
import type { SubscriptionSnapshot } from '../../events/catalogue.js'
import { runSubscriptionReconfigure, type SubscriptionRunner } from '../../shared/subscription-reconfigure.js'
import { recoverDeliveries } from '../delivery-recovery.js'
import { evaluateSubscription } from '../evaluate.js'
import type { BillingSourceContext } from '../mapping.js'
import { applySnapshot } from '../snapshot-store.js'
import { MAPPING, seedTenant, snapshotOf } from './support.js'

export const MINUTE = 60_000
type Lines = SubscriptionSnapshot['lines']
export const crm = { product_code: 'APP-CRM', quantity: 1, free_until: null }
export const inbox = (channels?: number): Lines => [{ product_code: 'APP-INBOX', quantity: 1, free_until: null, ...(channels === undefined ? {} : { limits: { 'inbox.channels': channels } }) }]

/** What a workspace's Odoo holds. */
type OdooState = { revision: string | null; features: Record<string, boolean | number | null>; digest: string | null; modules: string[]; validUntil: string | null; validUntilRevision: number; overUsed?: number }
export type Workspace = Awaited<ReturnType<ReturnType<typeof deliveryWorkspaces>['workspace']>>

/** Workspaces with real deliveries: the engine runs them against an Odoo that the test holds. The suite publishes the catalog release first. */
export function deliveryWorkspaces(pool: Pool) {
  const ctx: BillingSourceContext = { mapping: { ...MAPPING, products: { ...MAPPING.products, 'APP-INBOX': { kind: 'app', app: 'inbox' } } }, now: () => new Date() }
  const tenants: string[] = []
  let counter = 0
  /** Nothing is left open for the suites that share this database. */
  const close = async () => {
    await pool.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE control_tenant_id=ANY($1::uuid[]) AND state IN ('queued','running','needs_intervention')", [tenants])
    await pool.end()
  }

  /** A workspace that runs a delivered release of these lines, with what its Odoo holds. `delivered: false` leaves its first delivery queued. */
  async function workspace(lines: Lines, { delivered = true } = {}) {
    const id = Date.now() * 10 + ++counter, tenantId = await seedTenant(pool)
    const odoo: OdooState = { revision: null, features: {}, digest: null, modules: [], validUntil: null, validUntilRevision: 0 }
    let revision = 0
    tenants.push(tenantId)
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Overlap customer',$2)", [randomUUID(), tenantId])
    const evaluateAt = (now: Date) => transaction(pool, client => evaluateSubscription(client, String(id), { ...ctx, now: () => now }))
    const evaluate = () => evaluateAt(new Date())
    const change = (next: Lines, over: Partial<SubscriptionSnapshot> = {}) =>
      transaction(pool, client => applySnapshot(client, snapshotOf({ id, revision: ++revision, status: 'active', lines: next, ...over }), 'pull', ctx))
    const issue = async () => (await pool.query("SELECT detail FROM billing_source_issues WHERE kind='delivery_failed' AND subject=$1 AND resolved_at IS NULL", [`subscription:${id}`])).rows[0]?.detail
    /** Every failure this subscription ever had: one row is one message to the team. */
    const issues = async () => (await pool.query("SELECT id,resolved_at IS NULL AS open FROM billing_source_issues WHERE kind='delivery_failed' AND subject=$1", [`subscription:${id}`])).rows as { id: string; open: boolean }[]
    const row = async () => (await pool.query('SELECT hold,evaluated_at FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0]
    const jobs = async () => (await pool.query('SELECT id,state FROM shared_jobs WHERE control_tenant_id=$1 ORDER BY created_at,id', [tenantId])).rows as { id: string; state: string }[]
    /** Runs the queued job as the worker does, or takes up the stopped one (`from`) as it does after a lost lease. The tenant takes a job only from the revision it runs; `during` happens after the write and before the next heartbeat; the limit named by `overUsed` is below what the tenant uses. */
    const run = async (during?: () => Promise<unknown>, on = pool, from: 'queued' | 'needs_intervention' = 'queued') => {
      const taken = (await jobs()).find(job => job.state === from)
      if (!taken) throw new Error(`no ${from} job`)
      const runner: SubscriptionRunner = async ({ job, assertOwned, onMutationPermit }) => {
        const { authority } = job
        if (![null, authority.previous_revision_id, authority.target_revision_id].includes(odoo.revision)) throw new Error('stale_target')
        if (odoo.overUsed !== undefined && authority.entitlement.features['inbox.channels'] === odoo.overUsed) throw new Error('downgrade_below_usage')
        await assertOwned()
        onMutationPermit()
        Object.assign(odoo, { revision: authority.target_revision_id, features: authority.entitlement.features, digest: authority.entitlement.digest, modules: authority.entitlement.modules,
          validUntil: authority.commercial_valid_until ?? null, validUntilRevision: authority.commercial_valid_until_revision ?? odoo.validUntilRevision })
        await during?.()
        await assertOwned()
        return { order_id: authority.order_id, database: job.binding.database, tenant_id: job.binding.database, target_revision_id: authority.target_revision_id,
          observed_entitlement_digest: authority.entitlement.digest, observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1 }
      }
      const result = await runSubscriptionReconfigure(on, taken.id, runner, from !== 'queued')
      if (result.state === 'contended') throw new Error('another suite left a running job in this database')
      return result
    }
    /** What the worker's ticks do until nothing is left: the recovery, the evaluation, then the queued job. */
    const settle = async () => {
      for (let tick = 0; tick < 4; tick++) {
        await recoverDeliveries(pool, new Date(Date.now() + tick * 2 * 60 * MINUTE))
        await evaluate()
        if ((await jobs()).some(job => job.state === 'queued')) await run().catch(error => { if (!(error instanceof Error) || error.message.startsWith('another suite')) throw error })
      }
    }
    await change(lines)
    await pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [id, tenantId])
    await evaluate()
    if (delivered) {
      await run()
      await evaluate()
      expect(await row()).toMatchObject({ hold: null })
    }
    return { id: String(id), tenantId, odoo, before: { ...odoo }, evaluate, evaluateAt, change, row, jobs, issue, issues, run, settle }
  }
  return { ctx, workspace, close }
}
