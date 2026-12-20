import type { PoolClient } from 'pg'
import { appliedAgreement, scheduledAgreement, type AgreementRecord } from './agreement-records.js'
import { compileLatest } from './agreement-target.js'
import type { Money } from './billing-notices.js'
import { CommercialHttpError } from './http-error.js'
import { nextRenewalTotal } from './renewal-charge.js'
import { previewUsageFit, type UsageFit } from './usage.js'

/** What is known ahead of the renewal day about the agreement that waits for it. The renewal day itself decides with a fresh sample (`startScheduled`). */

type Q = Pick<PoolClient, 'query'>
export type AboveUsage = Extract<UsageFit, { fit: 'above' }>

/** Whether the customer's use fits the agreement that waits, by the latest sample. One that can no longer be compiled is unknown here: the renewal run reports why. */
export async function scheduledFit(client: Q, agreement: AgreementRecord, now: Date): Promise<UsageFit> {
  const { rows: [running] } = await client.query(`SELECT s.id,s.tenant_id,r.snapshot#>'{entitlement,features}' AS features FROM subscriptions s
    JOIN subscription_revisions r ON r.id=s.applied_revision_id WHERE s.customer_id=$1`, [agreement.customer_id])
  try {
    const { features } = await compileLatest(client, agreement.terms)
    return await previewUsageFit(client, { tenant_id: running.tenant_id, subscription_id: running.id, previous: running.features, target: features, now })
  } catch (error) {
    if (!(error instanceof CommercialHttpError)) throw error
    return { fit: 'unknown', key: error.field ?? error.code }
  }
}

/** What the next renewal asks for. `waiting` is whether an agreement waits for that day; `above` is the limit that would keep it from starting. */
export type RenewalOutlook = { amount: Money; waiting: boolean; above: AboveUsage | null }

/**
 * The one answer to what the next renewal will cost: the agreement that waits for it, with its setup fee, or the one that runs when none waits or the customer
 * is above what the new one allows. The notice, its charge sentence and the charge check all read this. Null before anything was delivered.
 */
export async function renewalOutlook(client: Q, subscriptionId: string, now: Date): Promise<RenewalOutlook | null> {
  if (!await appliedAgreement(client, subscriptionId)) return null
  const next = await scheduledAgreement(client, subscriptionId)
  const fit = next && await scheduledFit(client, next, now)
  if (!next || fit?.fit === 'above') return { amount: await nextRenewalTotal(client, subscriptionId), waiting: !!next, above: fit?.fit === 'above' ? fit : null }
  const { recurring_minor, setup_fee_minor, currency, exponent } = next.terms
  return { amount: { minor: recurring_minor + setup_fee_minor, currency, exponent }, waiting: true, above: null }
}
