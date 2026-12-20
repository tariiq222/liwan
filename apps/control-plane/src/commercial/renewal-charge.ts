import type { PoolClient } from 'pg'
import { firstInvoiceTotalMinor, type AppliedConfiguration, type CatalogRelease, type Charge } from '@liwan/commercial-contracts'
import { chargeOfAgreement } from './agreement-charge.js'
import { appliedAgreement, setupFeeBilled } from './agreement-records.js'
import { recompiledEntitlementOn } from './catalog-entitlements.js'
import { getRelease } from './catalog-releases.js'
import { storeCharge } from './stored-charge.js'

/** What one period of the applied agreement costs, worked out and stored: the agreed amount, whatever any price says since, and the setup fee when nothing billed it yet. */
export async function renewalChargeOf(client: PoolClient, sub: Record<string, any>, applied: AppliedConfiguration, period: { start: string; end: string }): Promise<Charge> {
  // Delivering a new release is the publish's; a renewal keeps what is applied and only records a release that no longer fits it.
  await recompiledEntitlementOn(client, applied, await getRelease(client, applied.entitlement.catalog_release_id) as unknown as CatalogRelease, sub.id, 'pin')
  const agreement = (await appliedAgreement(client, sub.id))!
  const charge = chargeOfAgreement(agreement, { id: sub.id, revision: sub.revision }, { period, setup: !await setupFeeBilled(client, agreement.id) })
  await storeCharge(client, charge)
  return charge
}

/** What the next renewal of the applied agreement will ask for, before it is billed. */
export async function nextRenewalTotal(client: Pick<PoolClient, 'query'>, subscriptionId: string): Promise<{ minor: number; currency: string; exponent: number }> {
  const { id, terms } = (await appliedAgreement(client, subscriptionId))!
  return { minor: await setupFeeBilled(client, id) ? terms.recurring_minor : firstInvoiceTotalMinor(terms), currency: terms.currency, exponent: terms.exponent }
}
