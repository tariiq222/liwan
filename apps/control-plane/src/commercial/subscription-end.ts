import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import type { ProcessReason } from '@liwan/commercial-contracts'
import { riyadhDate } from '@liwan/commercial-contracts'
import { CommercialHttpError } from './http-error.js'
import { assertNotClaimed, invoiceUnderReviewSql, replacesHeldSql } from './invoice-due.js'
import { recordInvoiceVoided, recordStep } from './process-log.js'
import { disableAutoRenew } from './auto-renew.js'
import { endAgreements } from './agreement-records.js'
import { enqueueOutbox } from './outbox.js'

export const CANCELLATION_NOTICE_KIND = 'cancellation.notice'
/** Why a subscription ended: cancelled at once, its cancelled period ran out, its renewal invoice was voided to end it, the period it stood on was refunded, its first invoice after the trial stayed unpaid, or the workspace never got the trial a cancelled customer returned with. */
export type EndCause = 'cancelled_now' | 'period_end' | 'renewal_voided' | 'refund' | 'first_invoice_unpaid' | 'return_undelivered'
export type CancellationNoticePayload = { subscription_id: string; effective_on: string } & ({ type: 'cancelled' | 'resumed' | 'ending_soon' } | { type: 'ended'; cause: EndCause })

const END_REASON: Record<Ending['by'], ProcessReason> = { customer: 'customer_decision', vendor: 'vendor_decision', system: 'payment_overdue' }
type Ending = Fact & { now: Date }
type Fact = { cause: EndCause; actor: string; by: 'customer' | 'vendor' | 'system'; reason: string; metadata?: Record<string, unknown> }

/**
 * Voids everything the subscription still owes: each issued invoice, its order (a capture that lands later goes back by itself), the period it
 * was for and the branches it reserved. What it owes for a period already used is written off, which its step says with the amount. Returns the voided orders' ids.
 */
async function voidUnpaidInvoices(client: PoolClient, sub: { id: string }, actor: string, reason: ProcessReason): Promise<string[]> {
  const orders = (await client.query(`SELECT o.*,${replacesHeldSql('o')} AS used FROM orders o WHERE o.subscription_id=$1
    AND EXISTS (SELECT 1 FROM invoices i WHERE i.order_id=o.id AND i.status='issued') ORDER BY o.id FOR UPDATE OF o`, [sub.id])).rows
  const invoices = (await client.query("SELECT id,order_id,total_minor FROM invoices WHERE subscription_id=$1 AND status='issued' ORDER BY id FOR UPDATE", [sub.id])).rows
  // Finance decides a recorded transfer first. Read after the locks, which recording and reviewing one take too.
  if ((await client.query(`SELECT 1 FROM invoices i WHERE i.subscription_id=$1 AND ${invoiceUnderReviewSql('i.id')} LIMIT 1`, [sub.id])).rowCount)
    throw new CommercialHttpError('transfer_review_pending', 409)
  await assertNotClaimed(client, invoices.map(invoice => invoice.order_id))
  const unpaid = orders.filter(order => invoices.some(invoice => invoice.order_id === order.id)), ids = unpaid.map(order => order.id as string)
  await client.query('UPDATE orders SET cancelled=true,automatic_refund=true WHERE id=ANY($1::uuid[]) AND NOT cancelled', [ids])
  await client.query("UPDATE invoices SET status='void' WHERE id=ANY($1::uuid[])", [invoices.map(invoice => invoice.id)])
  await client.query("UPDATE renewals SET status='superseded' WHERE order_id=ANY($1::uuid[])", [ids])
  await client.query("UPDATE commercial_branches SET state='archived',archived_at=now() WHERE order_id=ANY($1::uuid[]) AND kind='extra' AND state='pending'", [ids])
  for (const order of unpaid) for (const invoice of invoices.filter(invoice => invoice.order_id === order.id))
    await recordInvoiceVoided(client, { actor, order, invoice_id: invoice.id, reason, written_off_minor: order.used ? Number(invoice.total_minor) : undefined })
  return ids
}

/** The fact that a subscription ended and why, which the vendor's log and the figures read. */
export async function recordEnding(client: PoolClient, sub: Record<string, any> & { id: string }, ending: Fact, voided: string[]): Promise<void> {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), ending.actor, 'subscription.cancellation_effective', sub.id, ending.reason, JSON.stringify({ cause: ending.cause, by: ending.by, previous_state: sub.state, voided_order_ids: voided, ...ending.metadata })])
}

/**
 * Ends a subscription now, whatever ends it: the one way into `cancelled`. Nothing is owed any more, nothing is charged, and the workspace goes
 * read-only with export (the status sync delivers it). What the customer already paid for is not touched; a change it paid for that failed to arrive is released at the next recovery pass, which refunds it. An undelivered order that was to open the subscription
 * is waited for no more, and the trial a return never got is none. The caller holds the subscription lock,
 * and has judged whether it may end. Refused while finance reviews a transfer, or the customer says it sent one. A vendor suspension stands beside the state
 * and stays.
 */
export async function endSubscriptionOn(client: PoolClient, sub: Record<string, any> & { id: string }, ending: Ending): Promise<void> {
  if (sub.state === 'cancelled') return
  const { actor, now } = ending, reason = ending.cause === 'return_undelivered' ? 'recorded' : END_REASON[ending.by]
  const voided = await voidUnpaidInvoices(client, sub, actor, reason)
  await client.query(`UPDATE orders SET fulfillment_retry_at=$2 WHERE subscription_id=$1 AND NOT cancelled AND fulfillment_state IN ('failed','needs_intervention') AND payment_state IN ('paid','not_required')`, [sub.id, now])
  await disableAutoRenew(client, sub.id, { actor, reason: 'The subscription ended' })
  await client.query(`UPDATE subscriptions SET state='cancelled',grace_ends_at=NULL,cancel_requested_at=NULL,cancel_requested_by=NULL,cancel_reason=NULL,
    target_revision_id=CASE WHEN EXISTS (SELECT 1 FROM orders o WHERE o.target_revision_id=subscriptions.target_revision_id AND (o.id=ANY($2::uuid[]) OR o.kind='new')) THEN NULL ELSE target_revision_id END,
    trial_ends_at=CASE WHEN restarted_at IS NOT NULL AND EXISTS (SELECT 1 FROM orders o WHERE o.target_revision_id=subscriptions.target_revision_id AND o.kind='new') THEN NULL ELSE trial_ends_at END,
    revision=revision+1 WHERE id=$1`, [sub.id, voided])
  await endAgreements(client, { id: sub.id, customer_id: sub.customer_id }, { actor, reason: 'vendor_decision' })
  await recordStep(client, { step: 'subscription.ended', actor, customer_id: sub.customer_id, subject: sub.id, reason,
    changes: { subscription_state: { from: sub.state, to: 'cancelled' }, end_cause: { from: null, to: ending.cause } } })
  await recordEnding(client, sub, ending, voided)
  await enqueueOutbox(client, { kind: CANCELLATION_NOTICE_KIND, aggregate_id: sub.id, dedupe_key: `ended:${sub.id}:${now.toISOString()}`,
    payload: { type: 'ended', cause: ending.cause, subscription_id: sub.id, effective_on: riyadhDate(now) } satisfies CancellationNoticePayload })
}
