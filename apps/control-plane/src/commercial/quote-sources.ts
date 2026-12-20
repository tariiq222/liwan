import type { PoolClient } from 'pg'
import { paidStorageGb, paidUnits, riyadhDate, type Price, type Quote } from '@liwan/commercial-contracts'
import { compilePlanEntitlements, sealEntitlement } from '@liwan/commercial-contracts/server'
import { loadCustomerTerms } from './customer-terms.js'
import { policyWire } from './policies.js'
import { CommercialHttpError } from './lifecycle.js'
import { bundleRevision, loadRelease } from './bundles.js'
import { planRevision } from './plans.js'
import { latestPublishedRelease } from './catalog-releases.js'

// The shared quote-source helpers live here, a leaf the quote, renewal and catalog layers import.
const bad = (code: string, field: string, status = 422) => new CommercialHttpError(code, status, field, [{ code, field }])

export type RevisionIds = { plan_revision_id: string; bundle_revision_ids: string[] }

/**
 * Shared quote/acceptance loader: customer-specific terms can never cross customer boundaries.
 * Every revision must be published and available, except those `applied` names: a subscription keeps
 * pricing and changing against the revisions it already runs after they are withdrawn from new sales.
 */
export async function loadQuoteSources(client: Pick<PoolClient, 'query'>, customerId: string, input: { plan_revision_id: string; bundle_revision_ids: string[]; terms_revision_id?: string | null }, applied: RevisionIds | null) {
  const p = await client.query('SELECT * FROM plan_revisions WHERE id=$1 FOR SHARE', [input.plan_revision_id])
  if (!p.rowCount) throw bad('not_found', 'plan_revision_id', 404)
  const row = p.rows[0]
  const visible = (r: any) => r.audience_customer_id === null || r.audience_customer_id === customerId
  if (!visible(row)) throw bad('not_found', 'plan_revision_id', 404)
  const ids = [...new Set([...row.included_bundle_revision_ids, ...input.bundle_revision_ids])]
  const b = ids.length ? await client.query('SELECT * FROM bundle_revisions WHERE id=ANY($1::uuid[]) FOR SHARE', [ids]) : { rows: [] as any[] }
  if (b.rows.length !== ids.length || b.rows.some(r => !visible(r))) throw bad('not_found', 'bundle_revision_ids', 404)
  const kept = new Set([applied?.plan_revision_id, ...(applied?.bundle_revision_ids ?? [])])
  if ([row, ...b.rows].some(r => !kept.has(r.id) && (r.status !== 'published' || !r.available))) throw bad('not_sellable', 'plan_revision_id')
  const bundles = ids.map(id => bundleRevision(b.rows.find(r => r.id === id)))
  // Nothing names a release when no bundle is involved: the entitlement then follows the newest release, the catalog being sold.
  const release = bundles[0] ? await loadRelease(client, bundles[0].catalog_release_id) : await latestPublishedRelease(client)
  if (!release) throw bad('release_missing', 'catalog_release_id')
  const policyResult = await client.query("SELECT * FROM pricing_policy_revisions WHERE id=$1 AND status='approved'", [row.policy_revision_id])
  if (!policyResult.rowCount) throw bad('policy_missing', 'policy_revision_id')
  const terms = await loadCustomerTerms(client, customerId, input.terms_revision_id)
  return { plan: planRevision(row), bundles, release, terms, policy: policyWire(policyResult.rows[0]) }
}

/** Bundle amounts of one cycle, plus a price-change adjustment, so a raised catalog price is what the next period records. */
function bundleMinorOf(lines: Quote['lines']) {
  const minor: Record<string, number> = Object.fromEntries(lines.filter(l => l.kind === 'bundle').map(l => [l.source_revision_id, l.amount.minor]))
  for (const line of lines) if (line.kind === 'adjustment' && line.key.startsWith('price_change:'))
    minor[line.source_revision_id] = (minor[line.source_revision_id] ?? 0) + line.amount.minor
  return minor
}

/**
 * The latest published revision of each owned add-on, for renewal pricing only. The subscription keeps naming
 * the revision it owns; this row is read for its price and never written onto the snapshot.
 */
export async function latestPublishedBundlePrices(client: Pick<PoolClient, 'query'>, bundleIds: string[], customerId: string) {
  const ids = [...new Set(bundleIds)]
  if (!ids.length) return new Map<string, { id: string; prices: Price[] }>()
  const rows = (await client.query(
    `SELECT DISTINCT ON (bundle_id) bundle_id, id, prices FROM bundle_revisions
     WHERE bundle_id = ANY($1::uuid[]) AND status='published' AND (audience_customer_id IS NULL OR audience_customer_id=$2)
     ORDER BY bundle_id, version DESC`,
    [ids, customerId],
  )).rows as { bundle_id: string; id: string; prices: Price[] }[]
  return new Map(rows.map(row => [row.bundle_id, { id: row.id, prices: row.prices }]))
}

export function pricingBaseline(quote: Quote, included: { extra_branches: number; users: number; storage_mb: number }) {
  // Persisted quotes do not include request kind. The full base line identifies
  // the target cycle: initial (including reselection) uses now; changes use renewal.
  const timing = quote.lines.find(l => l.key === 'base' && l.kind === 'base')?.timing
  const lines = quote.lines.filter(l => l.timing === timing && !l.key.endsWith(':delta'))
  const branch = lines.find(l => l.kind === 'branch')
  const users = lines.find(l => l.kind === 'users')
  const storage = lines.find(l => l.kind === 'storage')
  return { plan_revision_id: quote.plan_revision_id, bundle_revision_ids: quote.bundle_revision_ids,
    paid_extra_branches: paidUnits(quote.requested_extra_branches, included.extra_branches), base_minor: lines.find(l => l.kind === 'base')?.amount.minor ?? 0,
    paid_users: paidUnits(quote.requested_users, included.users), paid_storage_gb: paidStorageGb(quote.requested_storage_mb, included.storage_mb),
    bundle_minor: bundleMinorOf(lines),
    branch_unit_minor: branch && branch.quantity ? branch.amount.minor / branch.quantity : 0,
    user_unit_minor: users && users.quantity ? users.amount.minor / users.quantity : 0,
    storage_unit_minor: storage && storage.quantity ? storage.amount.minor / storage.quantity : 0 }
}

/** Reconstruct the same pricing baseline for revisions written before it was stored in the snapshot. */
export async function pricingOf(client: Pick<PoolClient, 'query'>, snapshot: Record<string, any>) {
  if (snapshot.pricing) return snapshot.pricing as ReturnType<typeof pricingBaseline>
  const quote = (await client.query('SELECT payload FROM commercial_quotes WHERE id=$1', [snapshot.quote_id])).rows[0]?.payload
  const plan = (await client.query('SELECT included_users,included_storage_mb FROM plan_revisions WHERE id=$1', [snapshot.plan_revision_id])).rows[0]
  if (!quote || !plan) throw bad('baseline_missing', 'subscription_id', 409)
  return pricingBaseline(quote, { extra_branches: snapshot.included_extra_branches, users: plan.included_users, storage_mb: plan.included_storage_mb })
}

type Pricing = {
  paid_extra_branches: number; paid_users: number; paid_storage_gb: number; base_minor: number
  bundle_minor: Record<string, number>; branch_unit_minor: number; user_unit_minor: number; storage_unit_minor: number
}

/**
 * Whether a subscription's applied pricing owes anything at renewal. The pricing baseline is the single record of
 * what a subscription costs per period, so a renewal that owes nothing (a free plan) needs no
 * invoice, no payment attempt, no return origin and no dunning. A snapshot without a baseline is treated as owing.
 */
export function owesAtRenewal(pricing: Pricing | undefined | null): boolean {
  if (!pricing) return true
  const bundles = Object.values(pricing.bundle_minor).reduce((sum, minor) => sum + minor, 0)
  return pricing.base_minor + bundles + pricing.paid_extra_branches * pricing.branch_unit_minor
    + pricing.paid_users * pricing.user_unit_minor + pricing.paid_storage_gb * pricing.storage_unit_minor > 0
}

/** `owesAtRenewal` as SQL over a pricing jsonb expression, for lists that cannot call the function. */
export const owesAtRenewalSql = (pricing: string) => `(${pricing} IS NULL OR (
  COALESCE((SELECT sum(value::numeric) FROM jsonb_each_text(${pricing}->'bundle_minor')), 0) + COALESCE((${pricing}->>'base_minor')::numeric, 0)
  + COALESCE((${pricing}->>'paid_extra_branches')::numeric * (${pricing}->>'branch_unit_minor')::numeric, 0)
  + COALESCE((${pricing}->>'paid_users')::numeric * (${pricing}->>'user_unit_minor')::numeric, 0)
  + COALESCE((${pricing}->>'paid_storage_gb')::numeric * (${pricing}->>'storage_unit_minor')::numeric, 0)) > 0)`

/** Whether two lists name the same records, in any order. */
export const sameIds = (a: string[], b: string[]) => a.length === b.length && [...a].sort().every((id, i) => id === [...b].sort()[i])

/** The quantities a configuration was bought with: the plan's included amounts plus what its pricing baseline bills. The trial checkout and the price shown for after the trial both start from these. */
export function purchasedQuantities(plan: { included_users: number; included_storage_mb: number }, snapshot: Record<string, any>, pricing: Pick<Pricing, 'paid_users' | 'paid_storage_gb' | 'paid_extra_branches'>) {
  return { users: plan.included_users + pricing.paid_users, storage_mb: plan.included_storage_mb + pricing.paid_storage_gb * 1024,
    extra_branches: Number(snapshot.included_extra_branches) + pricing.paid_extra_branches }
}

/** The catalog limit is a sales ceiling. An applied post-trial entitlement grants the purchased capacity. */
export function compilePurchasedEntitlement(input: Parameters<typeof compilePlanEntitlements>[0] & { extraBranches?: number }) {
  const entitlement = compilePlanEntitlements(input)
  if (input.extraBranches === undefined) return entitlement
  const ceiling = entitlement.features['branches.extra_limit']
  const extra = typeof ceiling === 'number' ? Math.min(ceiling, input.extraBranches) : input.extraBranches
  return sealEntitlement({ ...entitlement, features: { ...entitlement.features, 'branches.extra_limit': extra } })
}

/**
 * The period a subscription runs in, as a row of `period_start` and `period_end`: the one its latest delivered renewal paid for, or the one its
 * applied configuration started with. An ordinary renewal keeps the applied revision, so the snapshot alone goes on naming the first period.
 * `subscriptionId` and `snapshot` are SQL expressions.
 */
export const currentPeriodSql = (subscriptionId: string, snapshot: string) => `(SELECT period_start,period_end FROM (
    SELECT (${snapshot}->>'period_start')::date AS period_start,(${snapshot}->>'period_end')::date AS period_end,false AS renewed
    UNION ALL SELECT r.period_start,r.period_end,true FROM renewals r JOIN orders o ON o.id=r.order_id
      WHERE r.subscription_id=${subscriptionId} AND o.fulfillment_state='applied') periods
  ORDER BY period_start DESC,renewed DESC LIMIT 1)`

/** The same period for one subscription, the one definition that pricing, acceptance and a catalog release use. A running trial ends at its own date, which can be extended without a new revision. */
export async function currentPeriodOn(client: Pick<PoolClient, 'query'>, subscription: { id: string; state: string; trial_ends_at: Date | null }, snapshot: Record<string, any>): Promise<{ start: string; end: string }> {
  const { rows: [period] } = await client.query(`SELECT period_start::text AS start,period_end::text AS "end" FROM ${currentPeriodSql('$1', '$2::jsonb')} period`, [subscription.id, JSON.stringify(snapshot)])
  return { start: period.start, end: subscription.state === 'trialing' && subscription.trial_ends_at ? riyadhDate(subscription.trial_ends_at) : period.end }
}
