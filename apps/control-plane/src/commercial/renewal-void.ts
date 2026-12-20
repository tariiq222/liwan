import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import type { VoidRenewalOutcome } from '@liwan/commercial-contracts'
import { isConcurrencyAbort, transaction } from '../db.js'
import { CommercialHttpError } from './lifecycle.js'
import { endSubscriptionOn } from './subscription-end.js'
import { pendingChangeRefusal } from './cancellation-rules.js'
import { endDunning } from './renewals.js'
import { getVendorInvoice, type VendorInvoiceView } from './invoices.js'
import { neverPaidTrialSql } from './first-period.js'
import { LIVE_ATTEMPT_STATUSES } from './form-payments.js'
import { assertNotUnderReview, invoiceUnderReviewSql, replacesHeldSql, USED_PERIOD_UNPAID } from './invoice-due.js'
import { loadVoidSubject, voidRefusal } from './invoice-void-rules.js'

export type VoidRenewalInput = { invoice_id: string; actor: string; reason: string; outcome: VoidRenewalOutcome; now?: Date }

/**
 * A subscription's unpaid renewals: removed even for a hosted link still in flight, and any later capture goes to automatic
 * refund. `fromPeriodStart` null takes every period. The caller holds the subscription lock.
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
 * Why money for an unpaid order may still come, or null: finance reviews its transfer, a payment of it is open, or the customer says it transferred.
 * The caller has locked the order and its invoice in an earlier statement: opening a payment takes the one and a claim the other, so one that came first is seen.
 */
export async function moneyExpected(client: PoolClient, orderId: string): Promise<'transfer_review_pending' | 'payment_reconciliation_required' | 'transfer_claimed' | null> {
  const { review, live, claimed } = (await client.query(`SELECT EXISTS (SELECT 1 FROM invoices i WHERE i.order_id=$1 AND ${invoiceUnderReviewSql('i.id')}) AS review,
    EXISTS (SELECT 1 FROM payment_attempts a WHERE a.order_id=$1 AND a.status = ANY($2::text[])) AS live,
    EXISTS (SELECT 1 FROM bank_transfer_claims k JOIN invoices i ON i.id=k.invoice_id WHERE i.order_id=$1 AND k.value_date IS NOT NULL) AS claimed`, [orderId, LIVE_ATTEMPT_STATUSES])).rows[0]
  return review ? 'transfer_review_pending' : live ? 'payment_reconciliation_required' : claimed ? 'transfer_claimed' : null
}

/**
 * Takes back the unpaid first invoice because the trial, or what it will charge for, changes. The renewal run issues the next one. Refused while money
 * for it may exist: finance reviews its transfer, the customer says it transferred, or a card payment of it is open. Refused too when it is the debt for
 * a period already used. The caller holds the subscription.
 */
export async function withdrawFirstInvoice(client: PoolClient, subscriptionId: string): Promise<string[]> {
  const unpaid = (await client.query(`SELECT i.order_id,${replacesHeldSql('o')} AS used FROM renewals r JOIN subscriptions s ON s.id=r.subscription_id JOIN invoices i ON i.id=r.invoice_id JOIN orders o ON o.id=i.order_id
    WHERE r.subscription_id=$1 AND ${neverPaidTrialSql('s')} AND i.status='issued' ORDER BY i.id FOR UPDATE OF o,i`, [subscriptionId])).rows
  for (const { order_id, used } of unpaid) {
    if (used) throw new CommercialHttpError(USED_PERIOD_UNPAID, 409)
    const expected = await moneyExpected(client, order_id)
    if (expected) throw new CommercialHttpError(expected, 409)
  }
  return unpaid.length ? voidUnpaidRenewals(client, subscriptionId, null) : []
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
      state = await endDunning(client, subscription.id, { now, actor: input.actor, reason: 'invoice_voided', invoice_id: input.invoice_id })
    }
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)', [randomUUID(), input.actor, 'invoice.voided', input.invoice_id, input.reason,
      JSON.stringify({ outcome: input.outcome, subscription_id: subscription.id, order_id: order!.id, renewal_id: renewal!.id, previous_state: subscription.state, state })])
  }) } catch (error) {
    if (isConcurrencyAbort(error)) throw new CommercialHttpError('invoice_void_retry', 409)
    throw error
  }
  return (await getVendorInvoice(pool, input.invoice_id))!
}
