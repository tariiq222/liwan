import { tenantRetiringSql } from './tenant-deletion-read.js'
import type { Pool } from 'pg'
import { transaction } from '../db.js'
import { lockCustomerOf } from './form-payments.js'
import { CommercialHttpError } from './http-error.js'
import { recordStep, recordSubscriptionState } from './process-log.js'

export type TenantStatus = 'active' | 'suspended'
/** The tenant status a subscription asks for: an unpaid or a cancelled subscription and a vendor suspension stop the tenant; everything else lets it in. The triggers and the index of schema_098 hold the same rule. */
export const tenantStatusSql = (alias: string) => `CASE WHEN (${alias}.state IN ('suspended','cancelled') OR ${alias}.manual_suspension) THEN 'suspended' ELSE 'active' END`
/**
 * Why a tenant is suspended: `non_payment` (nothing pays for it: the dunning grace period ended, or the subscription was cancelled) keeps
 * sign-in, reads and export open in Odoo and refuses every write; `vendor` (a manual suspension) is the full lockout.
 */
export type SuspensionReason = 'non_payment' | 'vendor'
/** The reason of a suspended subscription, or NULL while the tenant is active. A manual suspension wins over the subscription's own state. */
export const suspensionReasonSql = (alias: string) => `CASE WHEN ${alias}.manual_suspension THEN 'vendor' WHEN ${alias}.state IN ('suspended','cancelled') THEN 'non_payment' END`
/** True while Odoo has not confirmed the wanted status and reason (a reason change alone is a change to push). Wrapped in CASE so PostgreSQL matches the partial index and extended statistics (schema_098) even without a SQL LIMIT. */
const tenantStatusUndelivered = (alias: string) => `(CASE WHEN (${alias}.tenant_status_pushed IS DISTINCT FROM ${tenantStatusSql(alias)} OR ${alias}.tenant_suspension_reason_pushed IS DISTINCT FROM ${suspensionReasonSql(alias)}) THEN true ELSE false END)`
/** Writes the tenant's Odoo profile status and suspension reason (the shared worker's Odoo adapter); resolves once Odoo confirmed it. */
export type TenantStatusRunner = (input: { tenant_id: string; status: TenantStatus; suspension_reason: SuspensionReason | null }) => Promise<unknown>

/**
 * Vendor action: stop the tenant now. The suspension stands beside the subscription's own state, which goes on (it may be paid, fall
 * overdue or be cancelled meanwhile), so a payment does not lift it; only `resumeSubscription` does. A subscription that never started has
 * nothing to stop.
 */
export async function suspendSubscription(pool: Pool, input: { subscription_id: string; reason: string; actor: string }) {
  await transaction(pool, async client => {
    await lockCustomerOf(client, input.subscription_id)
    const row = (await client.query("SELECT id,customer_id,state FROM subscriptions WHERE id=$1 AND state<>'pending' AND NOT manual_suspension FOR UPDATE", [input.subscription_id])).rows[0]
    if (!row) throw new CommercialHttpError('subscription_not_suspendable', 409)
    await client.query('UPDATE subscriptions SET manual_suspension=true,revision=revision+1 WHERE id=$1', [row.id])
    await recordSubscriptionState(client, { actor: input.actor, subscription: row, to: 'suspended', reason: 'vendor_decision', metadata: { operator_reason: input.reason } })
  })
}

/** Vendor action: lift the vendor's suspension. The account returns to whatever its own state is now, which may still be read-only. */
export async function resumeSubscription(pool: Pool, input: { subscription_id: string; reason: string; actor: string }) {
  await transaction(pool, async client => {
    await lockCustomerOf(client, input.subscription_id)
    const row = (await client.query('SELECT id,customer_id,state FROM subscriptions WHERE id=$1 AND manual_suspension FOR UPDATE', [input.subscription_id])).rows[0]
    if (!row) throw new CommercialHttpError('subscription_not_suspended', 409)
    await client.query('UPDATE subscriptions SET manual_suspension=false,revision=revision+1 WHERE id=$1', [row.id])
    await recordStep(client, { step: 'subscription.resumed', actor: input.actor, customer_id: row.customer_id, subject: row.id, reason: 'vendor_decision',
      changes: { subscription_state: { from: 'suspended', to: row.state } }, metadata: { operator_reason: input.reason } })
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
 * Converges every tenant's Odoo status to its subscription: a vendor suspension stops its users, an unpaid or cancelled
 * subscription leaves them read-only, anything else lets them in.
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
