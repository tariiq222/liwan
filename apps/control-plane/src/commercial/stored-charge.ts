import type { PoolClient } from 'pg'
import { chargeSchema, moneySchema, quoteSchema, type Charge, type Money, type Quote } from '@liwan/commercial-contracts'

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
    recurring_total_minor: quote.next_renewal.minor, expires_at: quote.expires_at, digest: quote.digest,
  }
}

/** The charge an order was placed on, by the id the order keeps, or null when there is none. */
export async function storedCharge(client: Pick<PoolClient, 'query'>, id: string): Promise<Charge | null> {
  const row = (await client.query('SELECT payload FROM commercial_quotes WHERE id=$1', [id])).rows[0]
  return row ? chargeSchema.parse(chargeOfQuote(quoteSchema.parse(row.payload))) : null
}

/** What the next cycle of a stored charge costs, tax included. It reads that amount alone, so a charge kept in an earlier shape still answers. */
export async function storedRecurring(client: Pick<PoolClient, 'query'>, id: string): Promise<Money | null> {
  const row = (await client.query("SELECT payload->'next_renewal' AS amount FROM commercial_quotes WHERE id=$1", [id])).rows[0]
  return row ? moneySchema.parse(row.amount) : null
}
