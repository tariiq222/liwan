import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import type { VoidRenewalOutcome } from '@liwan/commercial-contracts'
import { isConcurrencyAbort, transaction } from '../db.js'
import { CommercialHttpError } from './lifecycle.js'
import { endSubscriptionOn } from './subscription-end.js'
import { pendingChangeRefusal } from './cancellation-rules.js'
import { endDunning } from './renewals.js'
import { getVendorInvoice, type VendorInvoiceView } from './invoices.js'
import { assertNotUnderReview } from './invoice-due.js'
import { loadVoidSubject, voidRefusal } from './invoice-void-rules.js'

export type VoidRenewalInput = { invoice_id: string; actor: string; reason: string; outcome: VoidRenewalOutcome; now?: Date }

/**
 * The vendor's unpaid renewals of the configuration being locked: removed even for a hosted link still in flight, and
 * any later capture goes to automatic refund. `fromPeriodStart` null takes every period. The caller holds the subscription lock.
 * Refused while a transfer recorded for one of them waits for finance.
 */
export async function voidUnpaidRenewals(client: PoolClient, subscriptionId: string, fromPeriodStart: string | null) {
  const unpaid = (await client.query(`SELECT o.id,i.id AS invoice_id FROM renewals r
    JOIN orders o ON o.id=r.order_id JOIN invoices i ON i.id=r.invoice_id
    WHERE r.subscription_id=$1 AND ($2::date IS NULL OR r.period_start >= $2::date) AND i.status='issued' AND NOT o.cancelled
      AND o.payment_state='awaiting_payment' AND o.fulfillment_state='not_started'
    ORDER BY o.id FOR UPDATE OF o,i`, [subscriptionId, fromPeriodStart])).rows
  if (!unpaid.length) return []
  for (const row of unpaid) await assertNotUnderReview(client, row)
  const orderIds = unpaid.map(row => row.id)
  await client.query('UPDATE orders SET cancelled=true,automatic_refund=true WHERE id=ANY($1::uuid[])', [orderIds])
  await client.query("UPDATE invoices SET status='void' WHERE id=ANY($1::uuid[])", [unpaid.map(row => row.invoice_id)])
  await client.query("UPDATE renewals SET status='superseded' WHERE order_id=ANY($1::uuid[])", [orderIds])
  return orderIds
}

/**
 * Voids one unpaid renewal invoice for the vendor. In one transaction, with the subscription locked before the order, the invoice and the
 * renewal: the invoice becomes `void` (no credit note, nothing was received), the order is cancelled for automatic refund so a late capture
 * goes back, and the renewal is superseded so the period is free. Card charges and dunning stop by themselves (they read only issued
 * invoices of orders that are not cancelled). `rebill` leaves the subscription to the next renewal run, which issues a new invoice for
 * the same period. `end` ends the subscription at once, whatever state dunning left it in: everything else it owes is voided with this
 * invoice, and the customer is told by the notice of the end.
 * Asking again on a voided invoice returns its current view and writes nothing. Other writers lock in other orders (see `loadVoidSubject`), so
 * the database may abort this transaction as a deadlock or serialization failure: nothing was written and the answer is the retryable 409 `invoice_void_retry`.
 */
export async function voidRenewalInvoice(pool: Pool, input: VoidRenewalInput): Promise<VendorInvoiceView> {
  const now = input.now ?? new Date()
  try { await transaction(pool, async client => {
    const subject = await loadVoidSubject(client, input.invoice_id, true)
    if (!subject) throw new CommercialHttpError('not_found', 404)
    if (subject.invoice.kind === 'renewal' && subject.invoice.status === 'void') return
    const refusal = await voidRefusal(client, subject)
    if (refusal) throw new CommercialHttpError(refusal, 409)
    const { subscription, order, renewal } = subject
    if (input.outcome === 'end') {
      // The cancellation rules refuse a changing subscription; a past-due one is exactly the case this action serves.
      const changePending = await pendingChangeRefusal(client, subscription)
      if (changePending) throw new CommercialHttpError(changePending, 409)
    }
    let state = 'cancelled'
    if (input.outcome === 'end') await endSubscriptionOn(client, subscription, { cause: 'renewal_voided', by: 'vendor', actor: input.actor, reason: input.reason, now })
    else {
      const voided = await voidUnpaidRenewals(client, subscription.id, renewal!.start as string)
      // Exactly this invoice's order: anything else would void a renewal nobody asked about.
      if (voided.length !== 1 || voided[0] !== order!.id) throw new CommercialHttpError('invoice_not_voidable', 409)
      state = await endDunning(client, subscription, { actor: input.actor, invoice_id: input.invoice_id, now })
    }
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)', [randomUUID(), input.actor, 'invoice.voided', input.invoice_id, input.reason,
      JSON.stringify({ outcome: input.outcome, subscription_id: subscription.id, order_id: order!.id, renewal_id: renewal!.id, previous_state: subscription.state, state })])
  }) } catch (error) {
    if (isConcurrencyAbort(error)) throw new CommercialHttpError('invoice_void_retry', 409)
    throw error
  }
  return (await getVendorInvoice(pool, input.invoice_id))!
}
