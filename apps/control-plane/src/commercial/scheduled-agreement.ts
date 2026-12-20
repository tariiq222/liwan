import type { PoolClient } from 'pg'
import type { Principal } from '@liwan/commercial-contracts'
import { chargeOfScheduled } from './agreement-charge.js'
import { recordAgreementStep, scheduledAgreement, type AgreementRecord } from './agreement-records.js'
import { compileLatest, targetOfAgreement } from './agreement-target.js'
import { currentPeriodOn } from './current-period.js'
import { CommercialHttpError, digestOf } from './lifecycle.js'
import { acceptOrderOn, clearUnpaidOrder, type orderView } from './orders.js'
import { topupOrderSql } from './topup-order.js'

const BILLING: Principal = { actor_id: 'system:billing', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: [] }

/** Why a scheduled agreement could not start: the limit the customer is above, what it uses and what was agreed. */
type Unfit = { agreement: AgreementRecord; limit_key: string; limit_used: number; limit_agreed: number }
/**
 * What the renewal run does about the agreement that waits for this day. `none`: nothing waits. `placed`: its change was ordered, and the renewal comes
 * at its amount once it is delivered. `wait`: money for another order may still come, so the next run asks again. `unfit`: the renewal is billed as before.
 */
type Start = { outcome: 'none' | 'wait' } | { outcome: 'placed'; order: ReturnType<typeof orderView> } | ({ outcome: 'unfit' } & Unfit)

/**
 * Starts the agreement that waits for the renewal day `on`, with a change that asks for nothing. One the customer has outgrown is answered `unfit`: the
 * running agreement renews at its own amount and this one goes on waiting (`deferScheduled`). That rule is here alone. The caller holds the customer and
 * the subscription, which has no other change on its way.
 */
export async function startScheduled(client: PoolClient, subscription: Record<string, any>, { on, now }: { on: string; now: Date }): Promise<Start> {
  const agreement = await scheduledAgreement(client, subscription.id)
  if (!agreement) return { outcome: 'none' }
  const topup = (await client.query(`SELECT o.id FROM orders o WHERE o.subscription_id=$1 AND ${topupOrderSql('o')} AND NOT o.cancelled AND o.payment_state='awaiting_payment'`, [subscription.id])).rows[0]
  if (topup && !await clearUnpaidOrder(client, topup.id, now, 'Left unpaid when the agreement changed')) return { outcome: 'wait' }
  const entitlement = await compileLatest(client, agreement.terms)
  const { snapshot } = (await client.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [subscription.applied_revision_id])).rows[0]
  // Until its renewal is billed the subscription stays in the period it paid for, which ends today: the change buys no day of the next one.
  const period = await currentPeriodOn(client, subscription as Parameters<typeof currentPeriodOn>[1], snapshot)
  const charge = chargeOfScheduled(agreement, { id: subscription.id, revision: subscription.revision }, on)
  await client.query('SAVEPOINT scheduled_agreement')
  try {
    const { order } = await acceptOrderOn(client, { expected_subscription_revision: subscription.revision, idempotency_key: `scheduled:${agreement.id}` }, digestOf({ agreement_id: agreement.id }), {
      charge, branches: null, topsUpOnly: async () => false, target: async () => targetOfAgreement(agreement, entitlement, period, on), agreement: async () => agreement.id,
    }, BILLING, now)
    return { outcome: 'placed', order }
  } catch (error) {
    if (!(error instanceof CommercialHttpError) || error.code !== 'downgrade_below_usage') throw error
    await client.query('ROLLBACK TO SAVEPOINT scheduled_agreement')
    const limit_key = error.field!
    return { outcome: 'unfit', agreement, limit_key, limit_used: Number(error.detail.used), limit_agreed: Number(entitlement.features[limit_key] ?? 0) }
  }
}

/** Writes that the renewal was billed without the agreement that waited for it, and why. The attention list shows it from this step until the agreement starts or is withdrawn. */
export const deferScheduled = (client: PoolClient, { agreement, limit_key, limit_used, limit_agreed }: Unfit) => recordAgreementStep(client, 'agreement.deferred', agreement, 'issued',
  { actor: BILLING.actor_id, reason: 'recorded' }, { limit_key: { from: null, to: limit_key }, limit_used: { from: null, to: limit_used }, limit_agreed: { from: null, to: limit_agreed } })
