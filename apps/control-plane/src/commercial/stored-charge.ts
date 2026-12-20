import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import { chargeSchema, type AppliedConfiguration, type Charge, type Money, type Quote } from '@liwan/commercial-contracts'
import { CommercialHttpError, digestOf } from './lifecycle.js'

/** The charge a quote asks for. One that owes nothing now has no lines, even when it shows prices, as a trial's does. */
export function chargeOfQuote(quote: Quote): Charge {
  const { minor, currency, exponent } = quote.due_now
  const now = minor === 0 ? [] : quote.lines.filter(l => l.timing === 'now')
  const sum = (tax: boolean) => now.reduce((total, l) => (l.kind === 'tax') === tax ? total + l.amount.minor : total, 0)
  return {
    id: quote.id, customer_id: quote.customer_id, subscription_id: quote.subscription_id, expected_subscription_revision: quote.expected_subscription_revision,
    currency, exponent,
    lines: now.map(l => ({ key: l.key, kind: l.kind, description: l.description, quantity: l.quantity, amount_minor: l.amount.minor,
      period_start: l.period_start, period_end: l.period_end, source_id: l.source_revision_id, ...(l.ai_topup ? { ai_topup: l.ai_topup } : {}) })),
    subtotal_minor: sum(false), tax_minor: sum(true), total_minor: minor,
    effective_date: quote.effective_date, period: { start: now[0]?.period_start ?? quote.effective_date, end: now[0]?.period_end ?? quote.next_renewal_at },
    recurring_total_minor: quote.next_renewal.minor, digest: quote.digest,
  }
}

/** A charge on the configuration a subscription already runs: it asks for `lines` now, and the next cycle costs what it did. Refused once the period is over: it renews first. */
export function chargeOnApplied({ subscription, applied, effective, end, lines = [] }: {
  subscription: { id: string; customer_id: string; revision: number }; applied: AppliedConfiguration; effective: string; end: string; lines?: Charge['lines']
}): Charge {
  if (effective > end) throw new CommercialHttpError('invalid_billing_period', 422)
  const total = lines.reduce((sum, line) => sum + line.amount_minor, 0)
  const body = {
    id: randomUUID(), customer_id: subscription.customer_id, subscription_id: subscription.id, expected_subscription_revision: subscription.revision,
    currency: applied.currency, exponent: applied.exponent, lines, subtotal_minor: total, tax_minor: 0, total_minor: total,
    effective_date: effective, period: { start: effective, end }, recurring_total_minor: applied.recurring_minor,
  }
  return { ...body, digest: digestOf(body) }
}

/** Keeps a charge for good. The order placed on it names it, in the same transaction. */
export async function storeCharge(client: Pick<PoolClient, 'query'>, charge: Charge): Promise<void> {
  await client.query('INSERT INTO charges(id,customer_id,payload,digest) VALUES($1,$2,$3,$4)', [charge.id, charge.customer_id, JSON.stringify(chargeSchema.parse(charge)), charge.digest])
}

/** The charge an order was placed on, by the id the order keeps. */
export async function storedCharge(client: Pick<PoolClient, 'query'>, id: string): Promise<Charge> {
  return chargeSchema.parse((await client.query('SELECT payload FROM charges WHERE id=$1', [id])).rows[0].payload)
}

/** What the next cycle of a stored charge costs, tax included. */
export async function storedRecurring(client: Pick<PoolClient, 'query'>, id: string): Promise<Money> {
  const { recurring_total_minor, currency, exponent } = await storedCharge(client, id)
  return { minor: recurring_total_minor, currency, exponent }
}
