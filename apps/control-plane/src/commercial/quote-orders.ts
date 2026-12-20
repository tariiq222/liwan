import type { Pool, PoolClient } from 'pg'
import { acceptQuoteRequestSchema, addCadence, chargeTargetSchema, quoteSchema, type AcceptQuoteRequest, type ChargeTarget, type Principal, type Quote } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { requireCapability } from './authorization.js'
import { CommercialHttpError, digestOf } from './lifecycle.js'
import { acceptOrderOn, findReplay, type OrderContext, type OrderRequest } from './orders.js'
import { assertPolicyIssuable } from './policies.js'
import { compilePurchasedEntitlement, currentPeriodOn, loadQuoteSources, pricingBaseline, pricingOf, sameIds, type RevisionIds } from './quote-sources.js'
import { chargeOfQuote } from './stored-charge.js'

/** Whether the quote asks for the configuration the subscription already runs, on the same terms. */
async function keepsConfiguration(client: PoolClient, quote: Quote, applied: Record<string, any>): Promise<boolean> {
  if (quote.plan_revision_id !== applied.plan_revision_id || (quote.terms_revision_id ?? null) !== (applied.terms_revision_id ?? null)
    || !sameIds(quote.bundle_revision_ids, applied.bundle_revision_ids) || JSON.stringify(quote.cadence) !== JSON.stringify(applied.cadence)) return false
  const plan = (await client.query('SELECT included_users AS users,included_storage_mb AS storage_mb FROM plan_revisions WHERE id=$1', [applied.plan_revision_id])).rows[0]
  const asked = pricingBaseline(quote, { ...plan, extra_branches: Number(applied.included_extra_branches) }), bought = await pricingOf(client, applied)
  return asked.paid_users === bought.paid_users && asked.paid_storage_gb === bought.paid_storage_gb && asked.paid_extra_branches === bought.paid_extra_branches
}

/** What the quote sells, compiled again from its own revisions: a quote whose sources moved is refused. */
async function targetOfQuote(client: PoolClient, quote: Quote, { kind, subscription, applied }: OrderContext): Promise<ChargeTarget> {
  // Only a new sale needs every revision sellable; a change keeps the revisions the subscription already applied.
  const sources = await loadQuoteSources(client, quote.customer_id, quote, kind === 'new' ? null : applied as RevisionIds | null)
  assertPolicyIssuable(sources.policy)
  // Null terms in a persisted quote means no terms, not the newest later revision.
  if (!quote.terms_revision_id) sources.terms = null
  const included = sources.terms?.included_extra_branches ?? sources.plan.included_extra_branches
  const entitlement = compilePurchasedEntitlement({ ...sources, quantities: { users: quote.requested_users, storage_mb: quote.requested_storage_mb },
    extraBranches: Math.max(quote.requested_extra_branches, included) })
  if (entitlement.digest !== quote.entitlement_digest) throw new CommercialHttpError('revision_conflict', 409)
  const period = applied ? await currentPeriodOn(client, subscription, applied) : { start: quote.effective_date, end: quote.next_renewal_at }
  return chargeTargetSchema.parse({
    entitlement, cadence: quote.cadence, period_start: period.start, period_end: period.end,
    term_start: applied?.term_start ?? period.start,
    term_end: applied?.term_end ?? addCadence(period.start, { unit: 'month', count: sources.terms?.term_months ?? sources.plan.term_months }, 1),
    extra_branch_count: quote.requested_extra_branches, included_extra_branches: included,
    source: {
      plan_revision_id: quote.plan_revision_id, bundle_revision_ids: quote.bundle_revision_ids, terms_revision_id: quote.terms_revision_id, policy_revision_id: quote.policy_revision_id,
      pricing: pricingBaseline(quote, { extra_branches: included, users: sources.plan.included_users, storage_mb: sources.plan.included_storage_mb }),
    },
  })
}

/** What an order is placed from when a quote is accepted. */
async function orderRequestOf(client: PoolClient, quote: Quote): Promise<OrderRequest> {
  const branches = (await client.query('SELECT adds,archive,restore,quoted_paid FROM branch_quote_requests WHERE quote_id=$1', [quote.id])).rows[0] ?? null
  return {
    charge: chargeOfQuote(quote), branches,
    keepsConfiguration: applied => keepsConfiguration(client, quote, applied),
    keepsTerms: applied => (quote.terms_revision_id ?? null) === (applied.terms_revision_id ?? null),
    target: context => targetOfQuote(client, quote, context),
  }
}

/** The transaction half of acceptance, shared with a trial order so both paths build one snapshot shape. */
export async function acceptQuoteOn(client: PoolClient, input: AcceptQuoteRequest, digest: string, quote: Quote, principal: Principal, now = new Date()) {
  return acceptOrderOn(client, input, digest, await orderRequestOf(client, quote), principal, now)
}

export async function acceptQuote(pool: Pool, value: unknown, principal: Principal) {
  requireCapability(principal, principal.kind === 'vendor' ? 'vendor.subscriptions.manage' : 'subscription.manage')
  const input = acceptQuoteRequestSchema.parse(value)
  const digest = digestOf(input)
  const quoteResult = await pool.query('SELECT payload FROM commercial_quotes WHERE id=$1', [input.quote_id])
  if (!quoteResult.rowCount) throw new CommercialHttpError('not_found', 404)
  const quote = quoteSchema.parse(quoteResult.rows[0].payload)
  if (principal.kind === 'customer' && quote.customer_id !== principal.customer_id) throw new CommercialHttpError('not_found', 404)
  if (principal.kind === 'vendor' && principal.customer_id && quote.customer_id !== principal.customer_id) throw new CommercialHttpError('not_found', 404)
  try {
    return await transaction(pool, client => acceptQuoteOn(client, input, digest, quote, principal))
  } catch (e) {
    if ((e as { code?: string }).code !== '23505') throw e
    const existing = await findReplay(pool, quote.customer_id, input, digest)
    if (existing) return existing
    throw new CommercialHttpError('revision_conflict', 409)
  }
}
