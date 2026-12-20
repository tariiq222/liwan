import type { Pool } from 'pg'
import { AI_TOPUP_CURRENCY, AI_TOPUP_EXPONENT, AI_UNITS_MAX, sarMinorToAiUnits, type Money } from '@liwan/commercial-contracts'
import { CommercialHttpError } from './http-error.js'
import { aiBillingSettings, grantedUnits } from './ai-ledger.js'

type Q = Pick<Pool, 'query'>

/**
 * What a top-up request buys: the amount must be one the vendor offers, in the subscription's currency, and the
 * resulting total must still fit what the entitlement can carry. Returns the one-time line's amount with the units and
 * rate of this moment, which payment later grants exactly.
 */
export async function resolveTopupAmount(client: Q, customerId: string, minor: number, applied: { currency: string }): Promise<{ amount: Money; units: number; usd_rate: string }> {
  const settings = await aiBillingSettings(client)
  if (!settings.topup_amounts_minor.includes(minor)) throw new CommercialHttpError('ai_topup_amount_not_offered', 422, 'ai_topup_minor')
  // A top-up is priced in riyals; a subscription in another currency cannot carry the line.
  if (applied.currency !== AI_TOPUP_CURRENCY) throw new CommercialHttpError('currency_mismatch', 422, 'ai_topup_minor')
  const units = sarMinorToAiUnits(minor, settings.usd_rate)
  if (await grantedUnits(client, customerId) + units > AI_UNITS_MAX) throw new CommercialHttpError('ai_balance_limit_exceeded', 422, 'ai_topup_minor')
  return { amount: { currency: AI_TOPUP_CURRENCY, exponent: AI_TOPUP_EXPONENT, minor }, units, usd_rate: settings.usd_rate }
}
