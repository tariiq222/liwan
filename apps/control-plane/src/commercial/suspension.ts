import type { Pool } from 'pg'
import { transaction } from '../db.js'
import { CommercialHttpError } from './lifecycle.js'
import { recordSubscriptionState } from './process-log.js'
import { commercialExpiryDate } from './fulfillment.js'
import { invoiceDueSql } from './invoice-due.js'
import { pushCommercialExpiry } from './expiry-push.js'
import { PENDING_STATUS_SQL, recordStatusPushFailure, recordStatusPushed, statusToPush, type SuspensionReason, type TenantStatus } from '../entitlements/lifecycle.js'

/** Writes the tenant's Odoo profile status and suspension reason (the shared worker's Odoo adapter); resolves once Odoo confirmed it. */
export type TenantStatusRunner = (input: { tenant_id: string; status: TenantStatus; suspension_reason: SuspensionReason | null }) => Promise<unknown>

/** States a vendor may suspend: the tenant is in use and not already stopped. */
export const SUSPENDABLE = ['active', 'past_due', 'trialing']

/** Vendor action: stop the tenant now. A payment does not lift it; only `resumeSubscription` does. */
export async function suspendSubscription(pool: Pool, input: { subscription_id: string; reason: string; actor: string }) {
  await transaction(pool, async client => {
    const row = (await client.query('SELECT id,customer_id,state FROM subscriptions WHERE id=$1 AND state = ANY($2::text[]) FOR UPDATE', [input.subscription_id, SUSPENDABLE])).rows[0]
    if (!row) throw new CommercialHttpError('subscription_not_suspendable', 409)
    await client.query("UPDATE subscriptions SET suspended_from=state,state='suspended',manual_suspension=true,revision=revision+1 WHERE id=$1", [row.id])
    await recordSubscriptionState(client, { actor: input.actor, subscription: row, to: 'suspended', reason: 'vendor_decision', metadata: { operator_reason: input.reason } })
  })
}

/**
 * Vendor action: let the tenant work again. A subscription that still owes an overdue invoice goes back to past due
 * with a fresh grace period (the plan's, at least one day), so the next dunning run does not stop it again at once.
 */
export async function resumeSubscription(pool: Pool, input: { subscription_id: string; reason: string; actor: string }) {
  await transaction(pool, async client => {
    const row = (await client.query(`SELECT s.id,s.customer_id,s.state,p.grace_days,s.suspended_from,s.trial_ends_at IS NOT NULL AND s.trial_outcome IS NULL AS has_expiry,EXISTS (SELECT 1 FROM invoices i WHERE i.subscription_id=s.id AND i.status='issued' AND ${invoiceDueSql('i')} < now()) AS overdue
      FROM subscriptions s LEFT JOIN subscription_revisions sr ON sr.id=s.applied_revision_id
      LEFT JOIN plan_revisions p ON p.id=(sr.snapshot->>'plan_revision_id')::uuid
      WHERE s.id=$1 AND s.state='suspended' FOR UPDATE OF s`, [input.subscription_id])).rows[0]
    if (!row) throw new CommercialHttpError('subscription_not_suspended', 409)
    const graceDays = Math.max(1, Number(row.grace_days ?? 0))
    // A suspended trial keeps its original clock and goes through the ordinary expiry transition.
    const next = row.suspended_from === 'trialing' ? 'trialing' : row.overdue ? 'past_due' : 'active'
    await client.query(`UPDATE subscriptions SET state=$2,manual_suspension=false,suspended_from=NULL,
      grace_ends_at=CASE WHEN $2='past_due' THEN now() + make_interval(days => $3::int) ELSE NULL END,revision=revision+1 WHERE id=$1`,
    [input.subscription_id, next, graceDays])
    // A trial's Odoo expiry (trial end plus grace) keeps the tenant read-only once it has passed, so the fresh grace period
    // has to reach Odoo too, as an ordinary revisioned expiry update. A paid subscription carries no Odoo expiry.
    if (next === 'past_due' && row.has_expiry) {
      const grace = (await client.query('SELECT grace_ends_at FROM subscriptions WHERE id=$1', [input.subscription_id])).rows[0].grace_ends_at
      await pushCommercialExpiry(client, input.subscription_id, commercialExpiryDate(grace, 0))
    }
    await recordSubscriptionState(client, { actor: input.actor, subscription: row, to: next, reason: 'vendor_decision', metadata: { operator_reason: input.reason } })
  })
}

/**
 * One tenant's push, from reading the desired state to recording the acknowledgement, under a session advisory lock on
 * a dedicated connection, so two workers can never run the effect for the same tenant at once (a slower older push
 * landing after a newer one would leave Odoo and the pushed status disagreeing). The lock is not a transaction:
 * no transaction stays open while the effect runs. The desired state is read again after the lock is held, so a state
 * that flipped since selection is pushed, not the stale one. A tenant another worker holds is skipped (`null`).
 */
async function pushUnderLock(pool: Pool, tenantId: string, runner: TenantStatusRunner): Promise<'pushed' | 'skipped' | null> {
  const client = await pool.connect()
  let locked = false, broken = false
  try {
    locked = (await client.query('SELECT pg_try_advisory_lock(hashtextextended($1,0)) AS ok', [`tenant-status:${tenantId}`])).rows[0].ok === true
    if (!locked) return null
    const current = await statusToPush(client, tenantId)
    if (!current || (current.pushed === current.wanted && current.pushed_reason === current.reason)) return 'skipped'
    await runner({ tenant_id: tenantId, status: current.wanted, suspension_reason: current.reason })
    await recordStatusPushed(client, tenantId, current.wanted, current.reason)
    return 'pushed'
  } finally {
    if (locked) {
      try { await client.query('SELECT pg_advisory_unlock(hashtextextended($1,0))', [`tenant-status:${tenantId}`]) } catch { broken = true }
    }
    // A connection that may still hold the lock is closed, which releases it.
    client.release(broken || undefined)
  }
}

/** The subscription of each tenant, which names the tenant in the run's result and log. */
async function subscriptionsOf(pool: Pool, tenantIds: string[]): Promise<Map<string, string>> {
  const rows = (await pool.query(`SELECT DISTINCT ON (tenant_id) tenant_id,id FROM subscriptions WHERE tenant_id=ANY($1::uuid[])
    ORDER BY tenant_id, created_at DESC, id DESC`, [tenantIds])).rows as { tenant_id: string; id: string }[]
  return new Map(rows.map(r => [r.tenant_id, r.id]))
}

/**
 * Converges every tenant's Odoo status to its entitlement status: a vendor suspension stops its users, a non-payment
 * suspension leaves them read-only, anything else lets them in.
 * The pushed status moves only after Odoo confirmed the write, so a failed push is retried (with backoff, so one
 * broken tenant cannot starve the others) and a state that flips while a push is in flight is corrected by the run after
 * it. A tenant with no enabled binding is not selected. Vendor suspensions go first. Each run is bounded: `limit` rows and
 * `budgetMs` of wall time. `busy` (a shared job that rules this tenant out) is checked before every row, and a row it
 * skips does not count toward `limit`. The result names each tenant by its subscription.
 */
export async function syncTenantStatus(pool: Pool, input: { runner: TenantStatusRunner; limit?: number; budgetMs?: number; busy?: (tenantId: string) => Promise<boolean>; log?: (message: string, error?: unknown) => void }) {
  const started = Date.now(), budget = input.budgetMs ?? 90_000, limit = input.limit ?? 5
  const due = (await pool.query(PENDING_STATUS_SQL)).rows as { tenant_id: string; wanted: TenantStatus }[]
  const subscriptions = await subscriptionsOf(pool, due.map(row => row.tenant_id))
  const pushed: string[] = [], failed: string[] = []
  let attempted = 0
  for (const row of due) {
    if (attempted >= limit || Date.now() - started >= budget) break
    if (await input.busy?.(row.tenant_id)) continue
    attempted++
    const id = subscriptions.get(row.tenant_id) ?? row.tenant_id
    const outcome = await pushUnderLock(pool, row.tenant_id, input.runner).catch(async error => {
      await recordStatusPushFailure(pool, row.tenant_id)
      input.log?.(`tenant status ${row.wanted} not pushed for subscription ${id}`, error)
      return 'failed' as const
    })
    if (outcome === 'pushed') pushed.push(id)
    else if (outcome === 'failed') failed.push(id)
  }
  return { pushed, failed }
}
