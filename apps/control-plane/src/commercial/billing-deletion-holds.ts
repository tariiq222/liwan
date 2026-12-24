import type { PoolClient } from 'pg'
import type { DeletionHold, DeletionHoldProvider, DeletionWho, RenewalOutcome } from '../entitlements/deletion-holds.js'
import { cancelRefusal } from './cancellation-rules.js'
import { cancelRenewalOn } from './cancellation.js'
import { disableAutoRenew } from './auto-renew.js'
import { sourceOf } from '../entitlements/source.js'

/** Billing's holds on a workspace deletion, in order. Money that moved after the window ended needs the vendor at once. */
const HOLDS: readonly DeletionHold[] = [
  { code: 'no_payment_in_flight', immediateAlert: false, sql: `NOT EXISTS (SELECT 1 FROM payment_attempts a JOIN orders o ON o.id=a.order_id WHERE o.customer_id=$1
      AND (a.status='unknown' OR (a.status IN ('created','redirected','pending') AND a.updated_at > now() - interval '24 hours') OR a.payment_hold_until > now()))` },
  { code: 'no_payment_after_due', immediateAlert: true, sql: `NOT EXISTS (SELECT 1 FROM payment_attempts a JOIN orders o ON o.id=a.order_id WHERE o.customer_id=$1 AND a.status='succeeded'
      AND (a.succeeded_at > $4::timestamptz OR (a.kind='bank_transfer' AND a.created_at > $4::timestamptz)) AND o.payment_state <> 'refunded')` },
  // A transfer the customer says it made and the operator has not recorded or rejected yet: money may be in the bank for an invoice that is still issued.
  { code: 'no_transfer_pending', immediateAlert: true, sql: `NOT EXISTS (SELECT 1 FROM bank_transfer_claims k JOIN invoices i ON i.id=k.invoice_id WHERE i.customer_id=$1 AND (i.status='issued' OR k.receipt_id IS NOT NULL))` },
  { code: 'no_charging_renewal', immediateAlert: false, sql: `NOT EXISTS (SELECT 1 FROM renewals r JOIN orders o ON o.id=r.order_id WHERE o.customer_id=$1 AND r.status='charging')` },
  { code: 'no_unfulfilled_order', immediateAlert: false, sql: `NOT EXISTS (SELECT 1 FROM orders o WHERE o.customer_id=$1 AND NOT o.cancelled AND o.payment_state='paid'
      AND o.fulfillment_state IN ('queued','applying','failed','needs_intervention'))` },
  { code: 'no_free_base_lock', immediateAlert: false, sql: `NOT EXISTS (SELECT 1 FROM free_base_locks f JOIN subscriptions s ON s.id=f.subscription_id WHERE s.customer_id=$1 AND f.state IN ('pending','ordered'))` },
]

/** The saved cards the deletion runner removes. */
async function freeze(client: Pick<PoolClient, 'query'>, customerId: string): Promise<{ cardIds: string[] }> {
  const rows = (await client.query("SELECT id AS v FROM payment_methods WHERE customer_id=$1 AND status<>'removed' ORDER BY id", [customerId])).rows
  return { cardIds: rows.map(r => String(r.v)) }
}

/** Stops the renewal at the period end through the cancellation path when the subscription can be cancelled; otherwise the deletion goes on and the reason is kept. */
async function stopRenewal(client: PoolClient, who: DeletionWho, customerId: string, requestId: string): Promise<RenewalOutcome> {
  const sub = (await client.query('SELECT *,renewal_at::text AS renewal_on FROM subscriptions WHERE customer_id=$1 FOR UPDATE', [customerId])).rows[0]
  if (!sub) return { outcome: 'not_cancellable', refusal: 'no_subscription' }
  // A confirmed deletion ends every automatic charge, whether or not the renewal can also be cancelled (the card record stays).
  await disableAutoRenew(client, sub.id, { actor: who.actor, reason: `Workspace deletion confirmed (request ${requestId})` })
  if (sub.cancel_requested_at) return { outcome: 'already_cancelled', refusal: null }
  const refusal = await cancelRefusal(client, sub)
  if (refusal) {
    // Parked because another source feeds the tenant: that is not the free base, and the notice says so.
    const parked = refusal === 'nothing_to_cancel' && !sub.renewal_at && sub.tenant_id && (await sourceOf(client, sub.tenant_id) ?? 'billing') !== 'billing'
    return { outcome: 'not_cancellable', refusal: parked ? 'renewal_parked' : refusal }
  }
  const now = (await client.query('SELECT now() AS now')).rows[0].now as Date
  await cancelRenewalOn(client, sub, { by: 'customer', actor: who.actor, reason: `Workspace deletion confirmed (request ${requestId})`, now, notify: false })
  return { outcome: 'cancelled', refusal: null }
}

export const billingDeletionHolds: DeletionHoldProvider = { holds: HOLDS, freeze, onConfirmed: stopRenewal }
