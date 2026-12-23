import type { PoolClient } from 'pg'
import { holdsFreeBaseLockSql } from './free-base.js'

/** Why billing's subscription is not settled; `code` is what a caller maps to its own refusal. */
export type BillingUnsettledCode = 'subscription_not_settled' | 'free_base_lock_open' | 'order_open' | 'payment_open'
export class BillingUnsettled extends Error {
  constructor(readonly code: BillingUnsettledCode, message: string) { super(message) }
}

const unsettled = (code: BillingUnsettledCode, message: string): never => { throw new BillingUnsettled(code, message) }

/**
 * The one definition of "billing has nothing of its own unsettled", for the writers that take a tenant out of billing's hands
 * (`handOver` to the billing source, a manual grant). Locks the tenant's subscription `FOR SHARE` and returns it, or `undefined`
 * when billing has none. Refuses (`BillingUnsettled`) a subscription that is not active, is suspended by hand, has a
 * cancellation or a change pending or a trial still running, holds a free-base lock, has an order that is unapplied, or
 * has money in flight: a bank transfer awaiting review, an invoice still open (issued), a credit note
 * not refunded yet. A credit-pending invoice is terminal, so it settles with its refunded credit note. With `moneyAllowed: false` (the zero-total switch) any order that took or needs payment refuses too;
 * with `true` a settled, applied paid order is history, while an order awaiting payment or a refund is not.
 */
export async function assertBillingSettled(client: Pick<PoolClient, 'query'>, tenantId: string, input: { moneyAllowed: boolean }): Promise<Record<string, any> | undefined> {
  const subscription = (await client.query('SELECT * FROM subscriptions WHERE tenant_id=$1 FOR SHARE', [tenantId])).rows[0]
  if (!subscription) return undefined
  const clean = subscription.state === 'active' && !subscription.manual_suspension && !subscription.cancel_requested_at
    && !subscription.target_revision_id && !(subscription.trial_ends_at && subscription.trial_ends_at > new Date())
  if (!clean) return unsettled('subscription_not_settled', `the billing subscription is not settled (${subscription.state})`)
  if ((await client.query(`SELECT ${holdsFreeBaseLockSql('s')} AS locked FROM subscriptions s WHERE s.id=$1`, [subscription.id])).rows[0].locked)
    return unsettled('free_base_lock_open', 'the billing subscription has a free-base lock open')
  const unpaid = input.moneyAllowed ? "payment_state IN ('awaiting_payment','refund_pending')" : "payment_state<>'not_required'"
  const orders = await client.query(`SELECT 1 FROM orders WHERE subscription_id=$1 AND NOT cancelled AND (fulfillment_state<>'applied' OR ${unpaid}) FOR SHARE`, [subscription.id])
  if (orders.rowCount) return unsettled('order_open', 'the billing subscription has an order that is not settled')
  const money = await client.query(`SELECT 1 FROM payment_attempts a JOIN orders o ON o.id=a.order_id WHERE o.subscription_id=$1 AND a.review_state='pending'
    UNION ALL SELECT 1 FROM invoices WHERE subscription_id=$1 AND status='issued'
    UNION ALL SELECT 1 FROM invoice_adjustments a JOIN invoices i ON i.id=a.invoice_id WHERE i.subscription_id=$1 AND a.kind='credit_note' AND a.status='pending'`, [subscription.id])
  if (money.rowCount) return unsettled('payment_open', 'the billing subscription has money in flight (a transfer under review, an open invoice or a refund not paid out)')
  return subscription
}

/**
 * Stops billing's own renewal of the tenant's subscription, which is what `generateRenewals` reads. A renewal sweep that
 * still writes an order for it is refused by the source guard of the seam and fails inside billing's own tables.
 */
export async function parkBillingSubscription(client: Pick<PoolClient, 'query'>, tenantId: string): Promise<void> {
  await client.query('UPDATE subscriptions SET renewal_at=NULL,revision=revision+1 WHERE tenant_id=$1 AND renewal_at IS NOT NULL', [tenantId])
}
