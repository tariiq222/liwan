import { tenantRetiringSql } from './tenant-deletion-read.js'
import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { transaction } from '../db.js'
import { CommercialHttpError } from './lifecycle.js'
import { commercialExpiryDate } from './fulfillment.js'
import { invoiceDueSql } from './invoice-due.js'
import { pushCommercialExpiry } from './expiry-push.js'

export type TenantStatus = 'active' | 'suspended'
/** The tenant status a subscription asks for: only `suspended` stops the tenant; every other state (cancelled included) lets it in. */
export const tenantStatusSql = (alias: string) => `CASE WHEN (${alias}.state='suspended' OR ${alias}.manual_suspension) THEN 'suspended' ELSE 'active' END`
/**
 * Why a tenant is suspended: `non_payment` (the dunning grace period ended) keeps sign-in and reads open in Odoo and
 * refuses every write until the invoice is paid; `vendor` (a manual suspension) is the full lockout.
 */
export type SuspensionReason = 'non_payment' | 'vendor'
/** The reason of a suspended subscription, or NULL while the tenant is active. A manual suspension wins over dunning. */
export const suspensionReasonSql = (alias: string) => `CASE WHEN ${alias}.manual_suspension THEN 'vendor' WHEN ${alias}.state='suspended' THEN 'non_payment' END`
/** True while Odoo has not confirmed the wanted status and reason (a reason change alone is a change to push). Wrapped in CASE so PostgreSQL matches the partial index and extended statistics (schema_089) even without a SQL LIMIT. */
const tenantStatusUndelivered = (alias: string) => `(CASE WHEN (${alias}.tenant_status_pushed IS DISTINCT FROM ${tenantStatusSql(alias)} OR ${alias}.tenant_suspension_reason_pushed IS DISTINCT FROM ${suspensionReasonSql(alias)}) THEN true ELSE false END)`
/** Writes the tenant's Odoo profile status and suspension reason (the shared worker's Odoo adapter); resolves once Odoo confirmed it. */
export type TenantStatusRunner = (input: { tenant_id: string; status: TenantStatus; suspension_reason: SuspensionReason | null }) => Promise<unknown>

/** States a vendor may suspend: the tenant is in use and not already stopped. */
const SUSPENDABLE = ['active', 'past_due', 'trialing']

async function audited(client: { query: Pool['query'] }, input: { subscription_id: string; actor: string; action: string; reason: string }) {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), input.actor, input.action, input.subscription_id, input.reason, JSON.stringify({})])
}

/** Vendor action: stop the tenant now. A payment does not lift it; only `resumeSubscription` does. */
export async function suspendSubscription(pool: Pool, input: { subscription_id: string; reason: string; actor: string }) {
  await transaction(pool, async client => {
    const updated = await client.query(`UPDATE subscriptions SET suspended_from=state,state='suspended',manual_suspension=true,revision=revision+1
      WHERE id=$1 AND state = ANY($2::text[]) RETURNING id`, [input.subscription_id, SUSPENDABLE])
    if (!updated.rowCount) throw new CommercialHttpError('subscription_not_suspendable', 409)
    await audited(client, { ...input, action: 'subscription.suspended' })
  })
}

/**
 * Vendor action: let the tenant work again. A subscription that still owes an overdue invoice goes back to past due
 * with a fresh grace period (the plan's, at least one day), so the next dunning run does not stop it again at once.
 */
export async function resumeSubscription(pool: Pool, input: { subscription_id: string; reason: string; actor: string }) {
  await transaction(pool, async client => {
    const row = (await client.query(`SELECT s.id,p.grace_days,s.suspended_from,s.trial_ends_at IS NOT NULL AND s.trial_outcome IS NULL AS has_expiry,EXISTS (SELECT 1 FROM invoices i WHERE i.subscription_id=s.id AND i.status='issued' AND ${invoiceDueSql('i')} < now()) AS overdue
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
    await audited(client, { ...input, action: 'subscription.resumed' })
  })
}

/**
 * One tenant's push, from reading the desired state to recording the acknowledgement, under a session advisory lock on
 * a dedicated connection, so two workers can never run the effect for the same tenant at once (a slower older push
 * landing after a newer one would leave Odoo and `tenant_status_pushed` disagreeing). The lock is not a transaction:
 * no transaction stays open while the effect runs. The desired state is read again after the lock is held, so a state
 * that flipped since selection is pushed, not the stale one. A tenant another worker holds is skipped (`null`).
 */
async function pushUnderLock(pool: Pool, row: { id: string; tenant_id: string }, runner: TenantStatusRunner): Promise<'pushed' | 'skipped' | null> {
  const client = await pool.connect()
  let locked = false, broken = false
  try {
    locked = (await client.query('SELECT pg_try_advisory_lock(hashtextextended($1,0)) AS ok', [`tenant-status:${row.tenant_id}`])).rows[0].ok === true
    if (!locked) return null
    const current = (await client.query(`SELECT ${tenantStatusSql('subscriptions')} AS wanted,${suspensionReasonSql('subscriptions')} AS reason,tenant_status_pushed AS pushed,tenant_suspension_reason_pushed AS pushed_reason
      FROM subscriptions WHERE id=$1 AND tenant_id IS NOT NULL`, [row.id])).rows[0] as { wanted: TenantStatus; reason: SuspensionReason | null; pushed: TenantStatus | null; pushed_reason: SuspensionReason | null } | undefined
    if (!current || (current.pushed === current.wanted && current.pushed_reason === current.reason)) return 'skipped'
    await runner({ tenant_id: row.tenant_id, status: current.wanted, suspension_reason: current.reason })
    await client.query('UPDATE subscriptions SET tenant_status_pushed=$2,tenant_suspension_reason_pushed=$3,tenant_status_failures=0,tenant_status_next_at=NULL WHERE id=$1', [row.id, current.wanted, current.reason])
    return 'pushed'
  } finally {
    if (locked) {
      try { await client.query('SELECT pg_advisory_unlock(hashtextextended($1,0))', [`tenant-status:${row.tenant_id}`]) } catch { broken = true }
    }
    // A connection that may still hold the lock is closed, which releases it.
    client.release(broken || undefined)
  }
}

/** Backoff after a failed push: 1, 2, 4 ... 60 minutes. */
const BACKOFF_SQL = "now() + LEAST(power(2, tenant_status_failures), 60) * interval '1 minute'"

export const PENDING_TENANT_STATUS_SQL = `SELECT s.id,s.tenant_id,${tenantStatusSql('s')} AS wanted FROM subscriptions s
    JOIN shared_registry_bindings b ON b.control_tenant_id=s.tenant_id AND b.enabled=true AND NOT b.retired
    WHERE ${tenantStatusUndelivered('s')} AND NOT ${tenantRetiringSql('s.customer_id')}
      AND (s.tenant_status_next_at IS NULL OR s.tenant_status_next_at <= now())
    ORDER BY s.manual_suspension DESC, s.tenant_status_next_at NULLS FIRST, s.id`

/**
 * Converges every tenant's Odoo status to its subscription: a vendor suspension stops its users, a non-payment suspension
 * leaves them read-only, anything else lets them in.
 * `tenant_status_pushed` moves only after Odoo confirmed the write, so a failed push is retried (with backoff, so one
 * broken tenant cannot starve the others) and a state that flips while a push is in flight is corrected by the run after
 * it. A tenant with no enabled binding is not selected. Vendor suspensions go first. Each run is bounded: `limit` rows and
 * `budgetMs` of wall time. `busy` (a shared job that rules this tenant out) is checked before every row, and a row it
 * skips does not count toward `limit`.
 */
export async function syncTenantStatus(pool: Pool, input: { runner: TenantStatusRunner; limit?: number; budgetMs?: number; busy?: (tenantId: string) => Promise<boolean>; log?: (message: string, error?: unknown) => void }) {
  const started = Date.now(), budget = input.budgetMs ?? 90_000, limit = input.limit ?? 5
  const due = (await pool.query(PENDING_TENANT_STATUS_SQL)).rows as { id: string; tenant_id: string; wanted: TenantStatus }[]
  const pushed: string[] = [], failed: string[] = []
  let attempted = 0
  for (const row of due) {
    if (attempted >= limit || Date.now() - started >= budget) break
    if (await input.busy?.(row.tenant_id)) continue
    attempted++
    const outcome = await pushUnderLock(pool, row, input.runner).catch(async error => {
      await pool.query(`UPDATE subscriptions SET tenant_status_failures=tenant_status_failures+1,tenant_status_next_at=${BACKOFF_SQL} WHERE id=$1
        AND ${tenantStatusUndelivered('subscriptions')}`, [row.id])
      input.log?.(`tenant status ${row.wanted} not pushed for subscription ${row.id}`, error)
      return 'failed' as const
    })
    if (outcome === 'pushed') pushed.push(row.id)
    else if (outcome === 'failed') failed.push(row.id)
  }
  return { pushed, failed }
}
