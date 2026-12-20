import type { PoolClient } from 'pg'
import type { Principal } from '@liwan/commercial-contracts'
import { chargeOfScheduled } from './agreement-charge.js'
import { recordAgreementStep, scheduledAgreement, type AgreementRecord } from './agreement-records.js'
import { compileLatest, targetOfAgreement } from './agreement-target.js'
import { enqueueBillingNotice, type DeferredNotice, type Money } from './billing-notices.js'
import { currentPeriodOn } from './current-period.js'
import { CommercialHttpError } from './http-error.js'
import { digestOf } from './digest.js'
import { acceptOrderOn, clearUnpaidOrder, type orderView } from './orders.js'
import { nextRenewalTotal } from './renewal-charge.js'
import { topupOrderSql } from './topup-order.js'
import { assertDowngradeFitsUsage } from './usage.js'

const BILLING: Principal = { actor_id: 'system:billing', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: [] }

/** Why a deferred agreement did not start, when it is the customer's use. Any other code is the workspace's own refusal. */
export const DOWNGRADE_REFUSED = 'downgrade_below_usage'
export const USAGE_UNAVAILABLE = 'usage_unavailable'
/** How long a renewal waits for a usage sample from its first attempt that found none, before it goes on without the new agreement. */
export const USAGE_SAMPLE_WAIT_HOURS = 24
const KEY_PREFIX = 'scheduled:'
/** One try per renewal day: a change the workspace refused is not placed again for that day, and is at the next one. */
const keyOf = (agreementId: string, on: string) => `${KEY_PREFIX}${agreementId}:${on}`
/** Whether this order starts an agreement that waited for its renewal day. */
export const isScheduledStart = (order: { idempotency_key: string }): boolean => order.idempotency_key.startsWith(KEY_PREFIX)

/** Why a scheduled agreement did not start on the renewal day `on`: the limit the customer is above when it is known, and otherwise the refusal alone. */
type Unfit = { agreement: AgreementRecord; on: string; code: string; limit: DeferredNotice['limit'] }
/**
 * What the renewal run does about the agreement that waits for this day. `none`: nothing waits, or the workspace already refused it for this day. `placed`: its change was ordered, and the renewal comes
 * at its amount once it is delivered. `wait`: money for another order may still come, so the next run asks again. `unfit`: the renewal is billed as before.
 */
type Start = { outcome: 'none' | 'wait' } | { outcome: 'placed'; order: ReturnType<typeof orderView> } | ({ outcome: 'unfit' } & Unfit)

/**
 * Starts the agreement that waits for the renewal day `on`, with a change that asks for nothing. One the customer has outgrown is answered `unfit`: the
 * running agreement renews at its own amount and this one goes on waiting (`deferScheduled`), and so does one whose workspace sent no usage sample for a day. One the workspace itself refuses ends the same way
 * (`releaseScheduled`). That rule is here alone. The caller holds the customer and the subscription, which has no other change on its way.
 */
export async function startScheduled(client: PoolClient, subscription: Record<string, any>, { on, now }: { on: string; now: Date }): Promise<Start> {
  const agreement = await scheduledAgreement(client, subscription.id)
  if (!agreement) return { outcome: 'none' }
  const idempotency_key = keyOf(agreement.id, on)
  if ((await client.query('SELECT 1 FROM orders WHERE customer_id=$1 AND idempotency_key=$2', [subscription.customer_id, idempotency_key])).rowCount) return { outcome: 'none' }
  const topup = (await client.query(`SELECT o.id FROM orders o WHERE o.subscription_id=$1 AND ${topupOrderSql('o')} AND NOT o.cancelled AND o.payment_state='awaiting_payment'`, [subscription.id])).rows[0]
  if (topup && !await clearUnpaidOrder(client, topup.id, now, 'Left unpaid when the agreement changed')) return { outcome: 'wait' }
  const entitlement = await compileLatest(client, agreement.terms)
  const { snapshot } = (await client.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [subscription.applied_revision_id])).rows[0]
  // Until its renewal is billed the subscription stays in the period it paid for, which ends today: the change buys no day of the next one.
  const period = await currentPeriodOn(client, subscription as Parameters<typeof currentPeriodOn>[1], snapshot)
  const charge = chargeOfScheduled(agreement, { id: subscription.id, revision: subscription.revision }, on)
  await client.query('SAVEPOINT scheduled_agreement')
  try {
    const { order } = await acceptOrderOn(client, { expected_subscription_revision: subscription.revision, idempotency_key }, digestOf({ agreement_id: agreement.id }), {
      charge, branches: null, topsUpOnly: async () => false, target: async () => targetOfAgreement(agreement.terms, entitlement, period, on), agreement_id: agreement.id,
    }, BILLING, now)
    return { outcome: 'placed', order }
  } catch (error) {
    const limit = exceededLimit(error, entitlement.features)
    if (!limit && !waitedForSample(error, subscription.usage_awaited_since, now)) throw error
    await client.query('ROLLBACK TO SAVEPOINT scheduled_agreement')
    return { outcome: 'unfit', agreement, on, code: limit ? DOWNGRADE_REFUSED : USAGE_UNAVAILABLE, limit }
  }
}

/** Whether the start failed for want of a usage sample, and earlier attempts of this renewal already waited for one long enough. */
const waitedForSample = (error: unknown, since: Date | null, now: Date): boolean => error instanceof CommercialHttpError && error.code === USAGE_UNAVAILABLE
  && since !== null && now.getTime() >= since.getTime() + USAGE_SAMPLE_WAIT_HOURS * 3_600_000

/** The limit a `downgrade_below_usage` refusal names, or null when the error is another one. */
function exceededLimit(error: unknown, agreed: Record<string, unknown>): DeferredNotice['limit'] {
  if (!(error instanceof CommercialHttpError) || error.code !== DOWNGRADE_REFUSED) return null
  return { key: error.field!, used: Number(error.detail.used), agreed: Number(agreed[error.field!] ?? 0) }
}

/**
 * Says that the renewal of the day `on` goes on without the agreement that waited for it, and why: a step of the customer's log, which the attention list shows
 * until the agreement starts or is withdrawn, and a notice that tells the customer what the renewal costs before anything is charged.
 */
export async function deferScheduled(client: PoolClient, subscriptionId: string, { agreement, on, code, limit }: Unfit, renewal: Money) {
  const said = (to: string | number) => ({ from: null, to })
  await recordAgreementStep(client, 'agreement.deferred', agreement, 'issued', { actor: BILLING.actor_id, reason: 'recorded', metadata: { refusal: code } },
    limit ? { limit_key: said(limit.key), limit_used: said(limit.used), limit_agreed: said(limit.agreed) } : {})
  await enqueueBillingNotice(client, `agreement_deferred:${agreement.id}:${on}`, { type: 'agreement_deferred', subscription_id: subscriptionId, amount: renewal,
    deferred: { above_limit: code === DOWNGRADE_REFUSED, limit } })
}

/**
 * Takes back the start of a scheduled agreement that the workspace refused before anything was written: its order is cancelled, the subscription keeps what it
 * runs, and the agreement waits for the next renewal. The next renewal run bills this one as before. The caller holds the customer, the subscription and the
 * order, and has proven that nothing was written.
 */
export async function releaseScheduled(client: PoolClient, subscription: Record<string, any>, order: Record<string, any>, code: string) {
  await client.query("UPDATE orders SET fulfillment_state='failed',cancelled=true,fulfillment_retry_at=NULL WHERE id=$1", [order.id])
  await client.query('UPDATE subscriptions SET target_revision_id=NULL,revision=revision+1 WHERE id=$1 AND target_revision_id=$2', [subscription.id, order.target_revision_id])
  const agreement = await scheduledAgreement(client, subscription.id)
  if (!agreement) return
  const features = async (revisionId: string) => (await client.query("SELECT snapshot#>'{entitlement,features}' AS features FROM subscription_revisions WHERE id=$1", [revisionId])).rows[0].features
  const agreed = await features(order.target_revision_id)
  let limit: DeferredNotice['limit'] = null
  // The workspace does not say which limit it is. A sample taken since may; when none does, the refusal alone is told.
  if (code === DOWNGRADE_REFUSED) try {
    await assertDowngradeFitsUsage(client, { tenant_id: subscription.tenant_id, subscription_id: subscription.id, previous: await features(subscription.applied_revision_id), target: agreed })
  } catch (error) {
    if (!(error instanceof CommercialHttpError)) throw error
    limit = exceededLimit(error, agreed)
  }
  await deferScheduled(client, subscription.id, { agreement, on: order.idempotency_key.slice(keyOf(agreement.id, '').length), code, limit }, await nextRenewalTotal(client, subscription.id))
}
