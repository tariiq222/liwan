import { riyadhDate } from '@liwan/commercial-contracts'
import type { Pool, PoolClient } from 'pg'
import { transaction } from '../db.js'
import { enqueueBillingNotice } from './billing-notices.js'
import { returnUnderWaySql } from './customer-return.js'
import { FIRST_INVOICE_VOID_DAYS } from './first-period.js'
import { firstInvoiceVoidSql } from './first-invoice-void.js'
import { lockCustomerOf } from './form-payments.js'
import { invoiceDueSql, invoiceHeldSql } from './invoice-due.js'
import { recordSubscriptionState } from './process-log.js'
import { firstPeriodOwesSql } from './agreement-records.js'
import { clearUnpaidChange } from './orders.js'
import { buildFirstRenewalOn } from './renewals.js'
import { endSubscriptionOn } from './subscription-end.js'
import { deletionClockRunningSql, tenantRetiringSql } from './tenant-deletion-read.js'

const ACTOR = 'system:trial-expiry'

/** Runs `step` for each subscription in its own transaction; a failure for one never rolls back or stops another's. */
export async function eachSubscription(pool: Pool, ids: string[], step: (client: PoolClient, id: string) => Promise<boolean>) {
  const done: string[] = [], failures: unknown[] = []
  for (const id of ids) {
    try { if (await transaction(pool, client => step(client, id))) done.push(id) }
    catch (error) { failures.push(error) }
  }
  if (failures.length) throw failures[0]
  return done
}

/** Ends every trial whose end has passed. A paid one is active already; a vendor suspension does not stop the clock. One not delivered yet has not begun: its delivery sets its end. */
export async function expireTrials(pool: Pool, input: { now: Date; subscription_id?: string }) {
  const due = (await pool.query(`SELECT s.id FROM subscriptions s WHERE s.state='trialing' AND s.applied_revision_id IS NOT NULL AND s.trial_ends_at <= $1
    AND NOT ${tenantRetiringSql('s.customer_id')} AND NOT ${returnUnderWaySql('s')} AND ($2::uuid IS NULL OR s.id=$2) ORDER BY s.id`, [input.now, input.subscription_id ?? null])).rows
  return { ended: await eachSubscription(pool, due.map(row => row.id), (client, id) => endTrialOn(client, id, input.now)) }
}

/**
 * One trial at its end. With its invoice unpaid the account goes read-only with export and keeps everything it had; while finance reviews the transfer, or
 * until the later date a rejection gave, the trial runs on. A configuration that costs nothing becomes active.
 */
async function endTrialOn(client: PoolClient, id: string, now: Date): Promise<boolean> {
  if (!await lockCustomerOf(client, id, { skip: true })) return false
  const sub = (await client.query(`SELECT * FROM subscriptions WHERE id=$1 AND state='trialing' AND applied_revision_id IS NOT NULL AND trial_ends_at <= $2 FOR UPDATE SKIP LOCKED`, [id, now])).rows[0]
  if (!sub) return false
  // Read after the lock: a transfer recorded or rejected while this run waited is already there.
  const invoice = (await client.query(`SELECT i.id,${invoiceDueSql('i')} AS due_at,${invoiceHeldSql('i.id')} AS held FROM invoices i JOIN renewals r ON r.invoice_id=i.id
    WHERE i.subscription_id=$1 AND i.status='issued' AND r.status<>'superseded'`, [id])).rows[0]
  if (!invoice) return endWithoutInvoice(client, sub, now)
  if (invoice.held || invoice.due_at > now) return false
  await stopUnpaid(client, sub, invoice.id)
  await client.query("UPDATE renewals SET status='suspended' WHERE invoice_id=$1", [invoice.id])
  const on = riyadhDate(new Date(invoice.due_at))
  await enqueueBillingNotice(client, `suspended:${id}:${on}`, { type: 'suspended', subscription_id: id, invoice_id: invoice.id, grace_ends_on: on })
  return true
}

async function stopUnpaid(client: PoolClient, sub: Record<string, any>, invoice_id?: string) {
  await client.query("UPDATE subscriptions SET state='suspended',grace_ends_at=NULL,revision=revision+1 WHERE id=$1", [sub.id])
  await recordSubscriptionState(client, { actor: ACTOR, subscription: sub, to: 'suspended', reason: 'payment_overdue', invoice_id })
}

/**
 * The end of a trial with no invoice. One that owes nothing activates with its renewal, and an order left unpaid makes way. A customer deleting its
 * workspace gets no invoice and is stopped without one; withdrawing the deletion brings it. Any other waits for its invoice, so nobody else is stopped
 * with nothing to pay: the trial runs on and the vendor sees it.
 */
async function endWithoutInvoice(client: PoolClient, sub: Record<string, any>, now: Date): Promise<boolean> {
  const { owes, deleting } = (await client.query(`SELECT ${firstPeriodOwesSql('r')} AS owes,${deletionClockRunningSql('$2')} AS deleting FROM subscription_revisions r WHERE r.id=$1`, [sub.applied_revision_id, sub.customer_id])).rows[0]
  if (owes) {
    if (deleting) await stopUnpaid(client, sub)
    return deleting
  }
  if (!await clearUnpaidChange(client, sub, now)) return false
  const current = (await client.query('SELECT * FROM subscriptions WHERE id=$1', [sub.id])).rows[0]
  const renewal = await buildFirstRenewalOn(client, current, now)
  return Boolean(renewal && !renewal.invoice)
}

/**
 * The first invoice after a trial, unpaid 30 days after it fell due: it is voided and the subscription ends. It waits while money may
 * still come for any invoice of the customer (finance reviews a transfer, the customer says it transferred, a payment is open) and while the vendor holds the account.
 * Money owed for what was already used is not wiped, so a subscription that owes it stays payable.
 */
export async function voidUnpaidFirstInvoices(pool: Pool, { now }: { now: Date }) {
  const due = `SELECT s.*,v.id AS invoice_id FROM subscriptions s CROSS JOIN LATERAL (${firstInvoiceVoidSql('s')}) v WHERE v.void_at <= $1`
  const ids = (await pool.query(`SELECT d.id FROM (${due}) d ORDER BY d.id`, [now])).rows.map(row => row.id)
  return eachSubscription(pool, ids, async (client, id) => {
    if (!await lockCustomerOf(client, id, { skip: true })) return false
    // The order too: opening a payment takes it, so one opened meanwhile is seen here or finds the order cancelled.
    if (!(await client.query('SELECT 1 FROM subscriptions WHERE id=$1 FOR UPDATE SKIP LOCKED', [id])).rowCount) return false
    await client.query("SELECT o.id FROM orders o JOIN invoices i ON i.order_id=o.id WHERE o.subscription_id=$1 AND i.status='issued' ORDER BY o.id FOR UPDATE OF o", [id])
    const sub = (await client.query(`SELECT d.* FROM (${due}) d WHERE d.id=$2`, [now, id])).rows[0]
    if (!sub) return false
    await endSubscriptionOn(client, sub, { cause: 'first_invoice_unpaid', by: 'system', actor: ACTOR, reason: `First invoice unpaid ${FIRST_INVOICE_VOID_DAYS} days after it fell due`, now, metadata: { invoice_id: sub.invoice_id } })
    return true
  })
}
