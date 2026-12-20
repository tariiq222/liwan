import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import type { AppliedConfiguration, Charge, Money } from '@liwan/commercial-contracts'
import { computeQuote } from '@liwan/commercial-contracts/server'
import { recompiledEntitlementOn } from './catalog-entitlements.js'
import { loadRelease } from './bundles.js'
import { assertPolicyIssuable, policyWire } from './policies.js'
import { latestPublishedBundlePrices, loadQuoteSources, pricingBaseline, purchasedQuantities } from './quote-sources.js'
import { chargeOfQuote, storeCharge } from './stored-charge.js'

/** An add-on whose price differs from what the last period billed. `key` names the add-on and the published revision that moved it. */
export type PriceChange = { key: string; name: string; previous: Money; next: Money }

/** The price the current period was billed at: the previous renewal's quote once one exists, otherwise the applied baseline. */
async function billedBundleMinor(client: PoolClient, subscriptionId: string, snapshot: Record<string, any>) {
  const row = (await client.query(`SELECT q.payload FROM renewals r JOIN orders o ON o.id=r.order_id
    JOIN commercial_quotes q ON q.id=o.charge_id WHERE r.subscription_id=$1 AND r.kind='renewal' AND r.status<>'superseded'
    ORDER BY r.period_start DESC, r.created_at DESC LIMIT 1`, [subscriptionId])).rows[0]
  if (!row) return (snapshot.pricing?.bundle_minor ?? {}) as Record<string, number>
  return pricingBaseline(row.payload, { extra_branches: 0, users: 0, storage_mb: 0 }).bundle_minor
}

/**
 * What one period of the applied configuration costs, worked out and stored. `livePrice` reads the latest published price of each owned add-on;
 * without it the period asks the price agreed when it was sold.
 */
export async function renewalChargeOf(client: PoolClient, sub: Record<string, any>, snapshot: Record<string, any>, { now, start, end, livePrice }: { now: Date; start: string; end: string; livePrice: boolean }): Promise<{ charge: Charge; price_changes: PriceChange[] }> {
  const applied = snapshot as Parameters<typeof loadQuoteSources>[2]
  // Never select a newer plan, bundle, policy or terms revision during renewal.
  const sources = await loadQuoteSources(client, sub.customer_id, applied, applied)
  if (!snapshot.terms_revision_id) sources.terms = null
  const policy = (await client.query('SELECT * FROM pricing_policy_revisions WHERE id=$1', [snapshot.policy_revision_id])).rows[0]
  if (!policy) throw new Error('pinned_policy_missing')
  sources.policy = policyWire(policy)
  assertPolicyIssuable(sources.policy)
  // The purchased quantities: what the customer bought, never what it happens to use.
  const { extra_branches: extraBranches, ...quantities } = purchasedQuantities(sources.plan, snapshot, snapshot.pricing)
  // Terms, applied in computeQuote, still win over a published price. The owned revision id is not replaced.
  const latest: Awaited<ReturnType<typeof latestPublishedBundlePrices>> = livePrice ? await latestPublishedBundlePrices(client, sources.bundles.map(b => b.bundle_id), sub.customer_id) : new Map()
  const catalogPrices = livePrice ? Object.fromEntries(sources.bundles.flatMap(b => {
    const published = latest.get(b.bundle_id)
    return published ? [[b.id, published.prices]] : []
  })) : undefined
  const billed = livePrice ? await billedBundleMinor(client, sub.id, snapshot) : undefined
  // A catalog follow delivers a feature change when the release is published; a renewal keeps what is applied and only records a release that no longer fits it.
  await recompiledEntitlementOn(client, snapshot as AppliedConfiguration, await loadRelease(client, snapshot.entitlement.catalog_release_id), sub.id, 'pin')
  const quote = computeQuote({ ...sources,kind:'new',cadence:snapshot.cadence,catalog_prices:catalogPrices,billed_bundle_minor:billed,
    requested_extra_branches: extraBranches, requested_users: quantities.users, requested_storage_mb: quantities.storage_mb,
    effective_date:start,period:{start,end},ids:{ id:randomUUID(),customer_id:sub.customer_id,subscription_id:sub.id,expected_subscription_revision:sub.revision },
    expires_at:new Date(now.getTime()+30*60_000).toISOString(),entitlement_digest:snapshot.entitlement.digest })
  await client.query('INSERT INTO commercial_quotes(id,customer_id,payload,digest,expires_at) VALUES($1,$2,$3,$4,$5)', [quote.id,sub.customer_id,JSON.stringify(quote),quote.digest,quote.expires_at])
  const charge = chargeOfQuote(quote)
  await storeCharge(client, charge)
  const charged = pricingBaseline(quote, { extra_branches: 0, users: 0, storage_mb: 0 }).bundle_minor
  const money = (minor: number): Money => ({ currency: quote.due_now.currency, exponent: quote.due_now.exponent, minor })
  const price_changes = sources.bundles.flatMap(bundle => {
    const published = latest.get(bundle.bundle_id)
    if (!published || !quote.lines.some(line => line.key === `price_change:${bundle.bundle_id}`)) return []
    return [{ key: `${bundle.bundle_id}:${published.id}`, name: bundle.name, previous: money(billed?.[bundle.id] ?? 0), next: money(charged[bundle.id] ?? 0) }]
  })
  return { charge, price_changes }
}
