import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import { chargeSchema, type AppliedConfiguration, type Charge } from '@liwan/commercial-contracts'
import { CommercialHttpError } from './http-error.js'
import { digestOf } from './digest.js'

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
