import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { CommercialError, compilePlanEntitlements, computeQuote } from '@liwan/commercial-contracts/server'
import { addCadence, daysBetween, riyadhDate, quotePreviewRequestSchema, quoteRequestSchema, quoteSchema, type CustomerTermsRevision, type Quote } from '@liwan/commercial-contracts'
import type { PoolClient } from 'pg'
import { transaction } from '../db.js'
import { CommercialHttpError, toIssue } from './lifecycle.js'
import { bundleRevision, loadRelease } from './bundles.js'
import { loadQuoteSources, pricingOf } from './quote-sources.js'
import { loadCustomerTerms } from './customer-terms.js'
import { latestPublishedRelease } from './catalog-releases.js'
import { planIssues, planRevision } from './plans.js'
import { assertPolicyIssuable, getPolicy } from './policies.js'
import { assertDowngradeFitsUsage } from './usage.js'
import { compilePurchasedEntitlement, unresolvedFreeBaseLock } from './free-base.js'
import { resolveTopupAmount } from './ai-topup.js'

const TTL_MS = 30 * 60 * 1000
const bad = (code: string, field: string, status = 422) => new CommercialHttpError(code, status, field, [{ code, field }])
/** A compiler refusal is a 422 with its code and field, exactly like one from `computeQuote` below. */
function compileOrRefuse<T>(compile: () => T): T {
  try { return compile() } catch (e) {
    if (e instanceof CommercialError) { const i = toIssue(e); throw bad(i.code, i.field ?? 'quantities') }
    throw e
  }
}

export async function previewQuote(pool: Pool, value: unknown, now: Date = new Date()): Promise<Quote> {
  const input = quotePreviewRequestSchema.parse(value)
  if (input.customer_id) {
    const { customer_id, ...request } = input
    // The preview is read-only (vendor.read): a quote stored for a customer is `createQuoteForCustomer`, behind the subscriptions capability.
    return buildQuote(pool, { customer_id, request }, now)
  }
  if (input.kind !== 'new') throw bad('customer_required', 'customer_id')
  if (input.terms_revision_id) throw bad('customer_required', 'customer_id')
  if (input.subscription_id) throw bad('invalid', 'subscription_id')
  if (input.ai_topup_minor !== undefined) throw bad('customer_required', 'customer_id')
  const customer = input.customer_id ?? 'preview'
  return transaction(pool, async client => {
    const p = await client.query('SELECT * FROM plan_revisions WHERE id=$1', [input.plan_revision_id])
    if (!p.rowCount) throw bad('plan_missing', 'plan_revision_id', 404)
    const planRow = p.rows[0]
    if (planRow.status !== 'published' || !planRow.available) throw bad('plan_unavailable', 'plan_revision_id')
    if (planRow.audience_customer_id !== null && planRow.audience_customer_id !== customer) throw bad('plan_missing', 'plan_revision_id', 404)
    const ids = [...new Set(input.bundle_revision_ids)]
    if (ids.length !== input.bundle_revision_ids.length) throw bad('bundle_duplicated', 'bundle_revision_ids')
    const b = ids.length ? await client.query('SELECT * FROM bundle_revisions WHERE id=ANY($1::uuid[])', [ids]) : { rows: [] as any[] }
    const byId = new Map(b.rows.map((r: any) => [r.id, r]))
    const bundleRows = ids.map(id => byId.get(id))
    for (const r of bundleRows) {
      if (!r) throw bad('bundle_missing', 'bundle_revision_ids')
      if (r.status !== 'published' || !r.available) throw bad('bundle_unavailable', 'bundle_revision_ids')
      if (r.audience_customer_id !== null && r.audience_customer_id !== customer) throw bad('bundle_missing', 'bundle_revision_ids', 404)
    }
    const planIds: string[] = [...planRow.included_bundle_revision_ids, ...planRow.optional_bundle_revision_ids]
    // A new sale with no bundle names no release: the quote compiles against the newest release, the catalog it sells.
    let releaseId: string | undefined = bundleRows[0]?.catalog_release_id
    if (!releaseId && planIds.length) releaseId = (await client.query('SELECT catalog_release_id FROM bundle_revisions WHERE id=$1', [planIds[0]])).rows[0]?.catalog_release_id
    const release = releaseId ? await loadRelease(client, releaseId) : await latestPublishedRelease(client)
    if (!release) throw bad('release_missing', 'catalog_release_id')
    const policy = await getPolicy(pool, planRow.policy_revision_id).catch(() => { throw bad('policy_missing', 'policy_revision_id') })
    assertPolicyIssuable(policy)
    const plan = planRevision(planRow), bundles = bundleRows.map(r => bundleRevision(r))
    try {
      const snapshot = compilePlanEntitlements({ release, plan, bundles, terms: null, quantities: { users: input.requested_users, storage_mb: input.requested_storage_mb } })
      const effective = input.effective_date ?? riyadhDate(now)
      const id = randomUUID()
      const quote = computeQuote({
        kind: 'new', plan, bundles, terms: null, cadence: input.cadence, requested_extra_branches: input.requested_extra_branches,
        requested_users: input.requested_users, requested_storage_mb: input.requested_storage_mb,
        effective_date: effective, period: { start: effective, end: addCadence(effective, input.cadence, 1) }, policy,
        ids: { id, customer_id: customer, subscription_id: null, expected_subscription_revision: 0 },
        expires_at: new Date(now.getTime() + TTL_MS).toISOString(), entitlement_digest: snapshot.digest,
      })
      await client.query('INSERT INTO commercial_quotes(id,customer_id,payload,digest,expires_at) VALUES($1,$2,$3,$4,$5)', [quote.id, customer, JSON.stringify(quote), quote.digest, quote.expires_at])
      return quoteSchema.parse(quote)
    } catch (e) {
      if (e instanceof CommercialError) { const i = toIssue(e); throw new CommercialHttpError(i.code, 422, i.field, [i]) }
      throw e
    }
  })
}
export async function getQuote(pool: Pool, id: string): Promise<Quote> {
  const r = await pool.query('SELECT payload FROM commercial_quotes WHERE id=$1', [id])
  if (!r.rowCount) throw new CommercialHttpError('quote_missing', 404)
  return quoteSchema.parse(r.rows[0].payload)
}
export { planIssues }

/** `pinTerms` is the customer's: a change prices with the terms of the applied configuration, none included, never the newest saved ones. */
/** `previewTerms`: undefined prices the newest saved terms and may be stored; a revision or null (no terms) prices exactly that. */
type QuoteInput = { customer_id: string; request: unknown; previewTerms?: CustomerTermsRevision | null; branchArchiveIds?: string[]; topupOnly?: true; pinTerms?: true; keepBranchLimit?: true }
/** The tenant never changes or prices its own subscription (sales-led deals): its one quote is the applied configuration plus an AI balance top-up. */
const selfChangeDisabled = () => new CommercialHttpError('self_change_disabled', 403)
async function quoteForCustomerOn(client: PoolClient, value: QuoteInput, now: Date, persist: boolean): Promise<Quote> {
  const input = quoteRequestSchema.parse(value.request)
  if (value.topupOnly && (input.ai_topup_minor === undefined || input.kind !== 'change')) throw selfChangeDisabled()
  const customer = await client.query('SELECT * FROM customers WHERE id=$1', [value.customer_id])
  if (!customer.rowCount) throw bad('not_found', 'customer_id', 404)
  const s = (await client.query('SELECT * FROM subscriptions WHERE customer_id=$1 FOR SHARE', [value.customer_id])).rows[0]
  if (input.subscription_id && input.subscription_id !== s?.id) throw bad('not_found', 'subscription_id', 404)
  if (input.expected_subscription_revision !== undefined && input.expected_subscription_revision !== (s?.revision ?? 0)) throw bad('revision_conflict', 'expected_subscription_revision', 409)
  if (input.kind === 'new' && s?.applied_revision_id) throw bad('revision_conflict', 'kind', 409)
  // The assisted onboarding is a first-order item at the vendor's fee, offered only while a fee is set.
  let onboarding: { amount: { currency: string; exponent: number; minor: number } } | null = null
  if (input.onboarding) {
    if (input.kind !== 'new' || s?.applied_revision_id) throw bad('onboarding_first_order_only', 'onboarding')
    const fee = (await client.query('SELECT onboarding_fee_minor,onboarding_currency,onboarding_exponent FROM billing_settings WHERE singleton')).rows[0]
    if (!fee || Number(fee.onboarding_fee_minor) <= 0) throw bad('onboarding_unavailable', 'onboarding')
    onboarding = { amount: { currency: fee.onboarding_currency, exponent: Number(fee.onboarding_exponent), minor: Number(fee.onboarding_fee_minor) } }
  }
  let current: any, applied: any, prorationCycleDays: number | undefined
  const effective = process.env.NODE_ENV !== 'production' && input.effective_date ? input.effective_date : riyadhDate(now)
  let period = { start: effective, end: addCadence(effective, input.cadence, 1) }
  if (input.kind === 'change') {
    if (!s?.applied_revision_id) throw bad('subscription_required', 'kind', 409)
    applied = (await client.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [s.applied_revision_id])).rows[0]?.snapshot
    if (!applied) throw bad('subscription_required', 'kind', 409)
    if (JSON.stringify(applied.cadence) !== JSON.stringify(input.cadence)) throw bad('cadence_change_unsupported', 'cadence')
    if (value.topupOnly && (input.plan_revision_id !== applied.plan_revision_id || !sameIds(input.bundle_revision_ids, applied.bundle_revision_ids) || input.terms_revision_id || input.requested_extra_branches !== applied.extra_branch_count)) throw selfChangeDisabled()
    period = appliedPeriod(s, applied)
    if (s.state === 'trialing' && !s.trial_ends_at && (await client.query(
      'SELECT 1 FROM public_signup_trials WHERE customer_id=$1 AND requires_first_login', [value.customer_id],
    )).rowCount) throw bad('trial_awaiting_first_login', 'subscription_id', 409)
    if (s.state === 'trialing' && s.trial_ends_at)
      prorationCycleDays = daysBetween(period.end, addCadence(period.end, input.cadence, 1))
    if (await unresolvedFreeBaseLock(client, s)) throw bad('lock_pending', 'subscription_id', 409)
    if (s.state === 'trialing' && s.trial_ends_at && new Date(s.trial_ends_at).getTime() <= now.getTime())
      throw bad('trial_ending', 'subscription_id', 409)
    if (s.manual_suspension) throw bad('subscription_suspended', 'subscription_id', 409)
    current = await pricingOf(client, applied)

  }
  // A change keeps quoting against the revisions the subscription already applied after they are
  // withdrawn from new sales; every other revision, and every revision of a new sale, must be sellable.
  const sources = await loadQuoteSources(client, value.customer_id, input, input.kind === 'change' ? applied : null)
  assertPolicyIssuable(sources.policy)
  if (value.pinTerms && applied) sources.terms = applied.terms_revision_id ? await loadCustomerTerms(client, value.customer_id, applied.terms_revision_id) : null
  if (value.previewTerms !== undefined) {
    if (value.previewTerms && value.previewTerms.customer_id !== value.customer_id) throw bad('not_found', 'customer_id', 404)
    sources.terms = value.previewTerms
  }
  // A one-time AI balance top-up: validated against the vendor's offer, charged now, never part of a renewal.
  const ai_topup = input.ai_topup_minor === undefined ? null : await resolveTopupAmount(client, value.customer_id, input.ai_topup_minor, sources.plan)
  const entitlement = compileOrRefuse(() => compilePurchasedEntitlement({ ...sources,
    quantities: { users: input.requested_users, storage_mb: input.requested_storage_mb },
    // The tenant is delivered its places, never the plan's ceiling (the ceiling is only what sales may sell).
    extraBranches: Math.max(input.requested_extra_branches, sources.terms?.included_extra_branches ?? sources.plan.included_extra_branches) }))
  // Users and storage are numeric limits of the entitlement (extra branches were compared above by count, so their limit, which an older snapshot holds as the plan ceiling, is left out): a request for any other number than the one running is a self change.
  // Only limits both snapshots carry are compared, so a catalog release published since does not turn a plain top-up away.
  if (value.topupOnly && Object.entries<unknown>(applied.entitlement?.features ?? {}).some(([key, limit]) => key !== 'branches.extra_limit' && (limit === null || typeof limit === 'number') && key in entitlement.features && entitlement.features[key] !== limit)) throw selfChangeDisabled()
  if (input.kind === 'change') await assertDowngradeFitsUsage(client, {
    tenant_id: customer.rows[0].tenant_id, subscription_id: s.id,
    previous: applied.entitlement?.features ?? {}, target: entitlement.features, branchArchiveIds: value.branchArchiveIds, now, keepBranchLimit: value.keepBranchLimit === true,
  })
  try {
    const quote = computeQuote({ ...sources, kind: input.kind, cadence: input.cadence, requested_extra_branches: input.requested_extra_branches,
      proration_cycle_days: prorationCycleDays,
      requested_users: input.requested_users, requested_storage_mb: input.requested_storage_mb,
      current, effective_date: effective, period, ids: { id: randomUUID(), customer_id: value.customer_id, subscription_id: s?.id ?? null, expected_subscription_revision: s?.revision ?? 0 },
      expires_at: new Date(now.getTime() + TTL_MS).toISOString(), entitlement_digest: entitlement.digest, onboarding, ai_topup })
    if (persist && value.previewTerms === undefined) await client.query('INSERT INTO commercial_quotes(id,customer_id,payload,digest,expires_at) VALUES($1,$2,$3,$4,$5)', [quote.id, value.customer_id, JSON.stringify(quote), quote.digest, quote.expires_at])
    return quoteSchema.parse(quote)
  } catch (e) {
    if (e instanceof CommercialError) { const i = toIssue(e); throw new CommercialHttpError(i.code, 422, i.field, [i]) }
    throw e
  }
}

/** The in-memory half of a customer quote: same validation and pricing, no `commercial_quotes` row. */
export function buildQuote(pool: Pool, value: QuoteInput, now = new Date()): Promise<Quote> {
  return transaction(pool, client => buildQuoteOn(client, value, now))
}
export function buildQuoteOn(client: PoolClient, value: QuoteInput, now: Date): Promise<Quote> {
  return quoteForCustomerOn(client, value, now, false)
}
const sameIds = (a: string[], b: string[]) => a.length === b.length && [...a].sort().every((id, i) => id === [...b].sort()[i])
export function createQuoteForCustomer(pool: Pool, value: QuoteInput, now = new Date()): Promise<Quote> {
  return transaction(pool, client => quoteForCustomerOn(client, value, now, true))
}

/** Trial dates can be extended without mutating the last applied revision. */
export function appliedPeriod(subscription: { state: string; trial_ends_at: Date | null }, applied: { period_start: string; period_end: string }) {
  return { start: applied.period_start, end: subscription.state === 'trialing' && subscription.trial_ends_at
    ? riyadhDate(subscription.trial_ends_at) : applied.period_end }
}
