import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import type { ProcessReason } from '@liwan/commercial-contracts'
import { riyadhDate } from '@liwan/commercial-contracts'
import { CommercialHttpError } from './lifecycle.js'
import { invoiceUnderReviewSql } from './invoice-due.js'
import { recordInvoiceVoided, recordSubscriptionState } from './process-log.js'
import { disableAutoRenew } from './auto-renew.js'
import { enqueueOutbox } from './outbox.js'

export const CANCELLATION_NOTICE_KIND = 'cancellation.notice'
/** Why a subscription ended: cancelled at once, its cancelled period ran out, its renewal invoice was voided to end it, or its first payment was refunded. */
export type EndCause = 'cancelled_now' | 'period_end' | 'renewal_voided' | 'refund'
export type CancellationNoticePayload = { subscription_id: string; effective_on: string } & ({ type: 'cancelled' | 'resumed' | 'ending_soon' } | { type: 'ended'; cause: EndCause })

type Ending = { cause: EndCause; actor: string; by: 'customer' | 'vendor'; reason: string; now: Date; metadata?: Record<string, unknown> }

/**
 * Voids everything the subscription still owes: each issued invoice, its order (a capture that lands later goes back by itself), the period it
 * was for and the branches it reserved. Returns the voided orders' ids.
 */
async function voidUnpaidInvoices(client: PoolClient, sub: { id: string }, actor: string, reason: ProcessReason): Promise<string[]> {
  const orders = (await client.query(`SELECT o.* FROM orders o WHERE o.subscription_id=$1
    AND EXISTS (SELECT 1 FROM invoices i WHERE i.order_id=o.id AND i.status='issued') ORDER BY o.id FOR UPDATE OF o`, [sub.id])).rows
  const invoices = (await client.query("SELECT id,order_id FROM invoices WHERE subscription_id=$1 AND status='issued' ORDER BY id FOR UPDATE", [sub.id])).rows
  // Finance decides a recorded transfer first. Read after the locks, which recording and reviewing one take too.
  if ((await client.query(`SELECT 1 FROM invoices i WHERE i.subscription_id=$1 AND ${invoiceUnderReviewSql('i.id')} LIMIT 1`, [sub.id])).rowCount)
    throw new CommercialHttpError('transfer_review_pending', 409)
  const unpaid = orders.filter(order => invoices.some(invoice => invoice.order_id === order.id)), ids = unpaid.map(order => order.id as string)
  await client.query('UPDATE orders SET cancelled=true,automatic_refund=true WHERE id=ANY($1::uuid[]) AND NOT cancelled', [ids])
  await client.query("UPDATE invoices SET status='void' WHERE id=ANY($1::uuid[])", [invoices.map(invoice => invoice.id)])
  await client.query("UPDATE renewals SET status='superseded' WHERE order_id=ANY($1::uuid[])", [ids])
  await client.query("UPDATE commercial_branches SET state='archived',archived_at=now() WHERE order_id=ANY($1::uuid[]) AND kind='extra' AND state='pending'", [ids])
  for (const order of unpaid) for (const invoice of invoices.filter(invoice => invoice.order_id === order.id))
    await recordInvoiceVoided(client, { actor, order, invoice_id: invoice.id, reason })
  return ids
}

/**
 * Ends a subscription now, whatever ends it: the one way into `cancelled`. Nothing is owed any more, nothing is charged, and the workspace goes
 * read-only with export (the status sync delivers it). What the customer already paid for is not touched. The caller holds the subscription lock,
 * and has judged whether it may end. Refused while finance reviews a transfer or while a free-base drop is being delivered. A vendor suspension
 * stands beside the state and stays.
 */
export async function endSubscriptionOn(client: PoolClient, sub: Record<string, any> & { id: string }, ending: Ending): Promise<void> {
  if (sub.state === 'cancelled') return
  const { actor, now } = ending, reason: ProcessReason = ending.by === 'customer' ? 'customer_decision' : 'vendor_decision'
  const lock = (await client.query("SELECT state FROM free_base_locks WHERE subscription_id=$1 AND state IN ('pending','ordered') FOR UPDATE", [sub.id])).rows[0]
  if (lock?.state === 'ordered') throw new CommercialHttpError('lock_pending', 409)
  const voided = await voidUnpaidInvoices(client, sub, actor, reason)
  if (lock) await client.query("UPDATE free_base_locks SET state='superseded',reason=NULL WHERE subscription_id=$1", [sub.id])
  await disableAutoRenew(client, sub.id, { actor, reason: 'The subscription ended' })
  await client.query(`UPDATE subscriptions SET state='cancelled',grace_ends_at=NULL,cancel_requested_at=NULL,cancel_requested_by=NULL,cancel_reason=NULL,
    target_revision_id=CASE WHEN EXISTS (SELECT 1 FROM orders o WHERE o.id=ANY($2::uuid[]) AND o.target_revision_id=subscriptions.target_revision_id) THEN NULL ELSE target_revision_id END,
    revision=revision+1 WHERE id=$1`, [sub.id, voided])
  await recordSubscriptionState(client, { actor, subscription: sub, to: 'cancelled', reason, metadata: { cause: ending.cause } })
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), actor, 'subscription.cancellation_effective', sub.id, ending.reason, JSON.stringify({ cause: ending.cause, by: ending.by, previous_state: sub.state, voided_order_ids: voided, ...ending.metadata })])
  await enqueueOutbox(client, { kind: CANCELLATION_NOTICE_KIND, aggregate_id: sub.id, dedupe_key: `ended:${sub.id}:${now.toISOString()}`,
    payload: { type: 'ended', cause: ending.cause, subscription_id: sub.id, effective_on: riyadhDate(now) } satisfies CancellationNoticePayload })
}
