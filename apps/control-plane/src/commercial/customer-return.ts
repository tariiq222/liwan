import type { PoolClient } from 'pg'
import type { ProcessReason } from '@liwan/commercial-contracts'
import { disableAutoRenew } from './auto-renew.js'
import { recordSubscriptionState } from './process-log.js'

/**
 * A cancelled customer returns on a new agreement: the same customer, workspace and subscription, and the terms of a first deal. Its order is a `new` one,
 * placed after the end. The return takes effect when the subscription leaves `cancelled`: at the issue for a trial, at the delivery for one that is paid
 * or owes nothing. Until then the workspace stays read-only with export.
 */
type Q = Pick<PoolClient, 'query'>

/** When the agreement a revision delivers was issued: the moment a life opened by it counts from. `revision` is a SQL expression. */
const issuedAtSql = (revision: string) => `(SELECT ia.issued_at FROM subscription_revisions ir JOIN agreements ia ON ia.id=ir.agreement_id WHERE ir.id=${revision})`

/** Whether the order still has to open the cancelled subscription again: it is the one the subscription waits for. The end takes that place from an opening order it finds undelivered (`endSubscriptionOn`). */
export const reopensSql = (order: string, subscription: string) =>
  `(${order}.kind='new' AND ${subscription}.state='cancelled' AND ${order}.target_revision_id IS NOT DISTINCT FROM ${subscription}.target_revision_id)`

/** Whether a return is on its way and not delivered yet: what the subscription has applied is still the configuration of its earlier life. `subscription` is its alias. */
export const returnUnderWaySql = (subscription: string) =>
  `EXISTS (SELECT 1 FROM orders wo WHERE wo.subscription_id=${subscription}.id AND wo.target_revision_id=${subscription}.target_revision_id AND NOT wo.cancelled
    AND wo.kind='new' AND wo.expected_applied_revision_id IS NOT NULL)`

type ReturnOrder = { id: string; subscription_id: string; target_revision_id: string }
/** The earlier life gives up the periods it had bought from this day on, so the new one can have those days. Each remembers the order it made way for. */
export const freeDaysForReturn = (client: Q, { id, subscription_id, target_revision_id }: ReturnOrder, from: string) =>
  client.query(`UPDATE renewals SET status='superseded',set_aside_by=$4 WHERE subscription_id=$1 AND period_start>=$2 AND status='paid' AND created_at<${issuedAtSql('$3')}`,
    [subscription_id, from, target_revision_id, id])
/** An order that ends undelivered bought no period: its own is free again, and what the earlier life set aside for it is as it was. */
export async function releasePeriodsOf(client: Q, orderId: string): Promise<void> {
  await client.query("UPDATE renewals SET status='superseded' WHERE order_id=$1", [orderId])
  await client.query("UPDATE renewals SET status='paid',set_aside_by=NULL WHERE set_aside_by=$1", [orderId])
}

/**
 * The step that started the life after the one something created at that moment belongs to: when it did, and what the subscription was when the earlier life ended.
 * No row for the present life. Both arguments are SQL expressions.
 */
export const nextLifeSql = (createdAt: string, subscriptionId: string) => `(SELECT n.id,(n.metadata->>'restarted_at')::timestamptz AS restarted_at,(n.metadata#>>'{earlier_life,started_at}')::timestamptz AS started_at,
    (n.metadata#>>'{earlier_life,trial_ends_at}')::timestamptz AS trial_ends_at,(n.metadata#>>'{earlier_life,left_service_at}')::timestamptz AS left_service_at
  FROM audit_events n WHERE n.step='subscription.resumed' AND n.subject=${subscriptionId}::text AND (n.metadata->>'restarted_at')::timestamptz>${createdAt} ORDER BY 2 LIMIT 1)`
/** Whether two moments of one subscription belong to the same life. */
export const sameLifeSql = (one: string, other: string, subscriptionId: string) =>
  `((SELECT l.id FROM ${nextLifeSql(one, subscriptionId)} l) IS NOT DISTINCT FROM (SELECT l.id FROM ${nextLifeSql(other, subscriptionId)} l))`

/**
 * Whether two orders of one subscription belong to the same life. An opening order that was not delivered is a life of its own: it began nothing yet, or never will.
 * Both arguments are aliases of `orders`.
 */
export const sameOrderLifeSql = (one: string, other: string, subscriptionId: string) => `(${orderLifeSql(one, subscriptionId)} IS NOT DISTINCT FROM ${orderLifeSql(other, subscriptionId)})`
export const orderLifeSql = (order: string, subscriptionId: string) =>
  `(CASE WHEN ${order}.kind='new' AND ${order}.fulfillment_state<>'applied' THEN ${order}.id ELSE (SELECT l.id FROM ${nextLifeSql(`${order}.created_at`, subscriptionId)} l) END)`

/**
 * Starts the new life. Its step keeps what the row forgets of the life before it, which the figures read. Automatic renewal goes on only by a consent given
 * since the agreement was issued. The caller holds the subscription.
 */
export async function restartSubscription(client: Q, order: ReturnOrder, { to, today, trial_ends_at, renewal_at, actor, reason }: {
  to: 'trialing' | 'active'; today: string; trial_ends_at: string | null; renewal_at: string; actor: string; reason: ProcessReason
}): Promise<void> {
  await freeDaysForReturn(client, order, today)
  const before = (await client.query('SELECT id,customer_id,state,restarted_at,trial_ends_at,left_service_at FROM subscriptions WHERE id=$1 FOR UPDATE', [order.subscription_id])).rows[0]
  const agreed = (await client.query(`SELECT COALESCE(auto_renew_consent_at>=${issuedAtSql('$2')},false) AS anew FROM subscriptions WHERE id=$1`, [before.id, order.target_revision_id])).rows[0]
  if (!agreed.anew) await disableAutoRenew(client, before.id, { actor, reason: 'A returning customer agrees to automatic renewal again' })
  const { restarted_at } = (await client.query(`UPDATE subscriptions SET state=$2,trial_ends_at=$3,renewal_at=$4,restarted_at=${issuedAtSql('$5')},grace_ends_at=NULL,revision=revision+1
    WHERE id=$1 RETURNING restarted_at`, [before.id, to, trial_ends_at, renewal_at, order.target_revision_id])).rows[0]
  await recordSubscriptionState(client, { actor, subscription: before, to, reason,
    metadata: { restarted_at, earlier_life: { started_at: before.restarted_at, trial_ends_at: before.trial_ends_at, left_service_at: before.left_service_at } } })
}
