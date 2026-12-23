import type { Config } from '../config.js'
import type { BillingSourceContext } from '../billing-source/mapping.js'

/** What the billing-source functions need: the operator mapping and the clock. Without the mapping the source is off. */
export function billingSourceContext(config: Config): BillingSourceContext {
  if (!config.billingSource) throw new Error('billing_source_unavailable: LIWAN_BILLING_SOURCE_MAPPING is not configured')
  return { mapping: config.billingSource.mapping, now: () => new Date() }
}

/** A Liwan subscription id as the source stores it: a positive integer that fits a bigint. */
export function liwanSubscriptionId(text: string | undefined): string {
  if (!text || !/^[1-9][0-9]{0,17}$/.test(text)) throw new Error('Liwan subscription id (a positive integer) required')
  return text
}
