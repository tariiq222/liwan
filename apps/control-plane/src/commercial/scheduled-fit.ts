import type { PoolClient } from 'pg'
import { appliedAgreement, scheduledAgreement, type AgreementRecord } from './agreement-records.js'
import { compileTerms } from './agreement-target.js'
import { latestPublishedRelease } from './catalog-releases.js'
import type { Money } from './billing-notices.js'
import { CommercialHttpError } from './http-error.js'
import { nextRenewalTotal } from './renewal-charge.js'
import { extraBranchCounts, latestSamples, previewUsageFit, type UsageFit } from './usage.js'

/** What is known ahead of the renewal day about the agreement that waits for it. The renewal day itself decides with a fresh sample (`startScheduled`). */

type Q = Pick<PoolClient, 'query'>
export type AboveUsage = Extract<UsageFit, { fit: 'above' }>

/**
 * Whether the customer's use fits each agreement that waits, by the latest sample. One that can no longer be compiled is unknown here: the renewal run reports why.
 * The release, the running subscriptions, their usage samples and their extra branches are read once for all of them, so a list of any length asks the same few questions.
 */
export async function scheduledFits(client: Q, agreements: AgreementRecord[], now: Date): Promise<Map<string, UsageFit>> {
  const fits = new Map<string, UsageFit>()
  if (!agreements.length) return fits
  const { rows } = await client.query(`SELECT s.customer_id,s.id,s.tenant_id,r.snapshot#>'{entitlement,features}' AS features FROM subscriptions s
    JOIN subscription_revisions r ON r.id=s.applied_revision_id WHERE s.customer_id=ANY($1::uuid[])`, [agreements.map(a => a.customer_id)])
  const running = new Map(rows.map(row => [row.customer_id, row]))
  const reads = { samples: await latestSamples(client, rows.flatMap(row => (row.tenant_id ? [row.tenant_id] : []))), branches: await extraBranchCounts(client, rows.map(row => row.id)) }
  const release = await latestPublishedRelease(client)
  for (const agreement of agreements) {
    const own = running.get(agreement.customer_id)
    try {
      if (!release) throw new CommercialHttpError('release_missing', 422, 'catalog_release_id')
      const { features } = compileTerms(release, agreement.terms)
      fits.set(agreement.id, await previewUsageFit(client, { tenant_id: own.tenant_id, subscription_id: own.id, previous: own.features, target: features, now }, reads))
    } catch (error) {
      if (!(error instanceof CommercialHttpError)) throw error
      fits.set(agreement.id, { fit: 'unknown', key: error.field ?? error.code })
    }
  }
  return fits
}

export async function scheduledFit(client: Q, agreement: AgreementRecord, now: Date): Promise<UsageFit> {
  return (await scheduledFits(client, [agreement], now)).get(agreement.id)!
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
