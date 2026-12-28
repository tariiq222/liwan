function shape(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && 'shape' in value ? (value.shape as Record<string, unknown>) : {}
}

/** Pending routes are admitted only by the installed owning contracts, never by an assumed server version. */
export function journeyContractSupport(contracts: object) {
  const available = contracts as Record<string, unknown>
  const parses = (name: string) => typeof (available[name] as { parse?: unknown } | undefined)?.parse === 'function'
  const customer = parses('TrackingHistoryPageSchema') && 'owner' in shape(available.CustomerSchema) && 'created_at' in shape(available.CustomerSchema)
  const crm = parses('CrmOpportunityHistorySchema') && 'won_at' in shape(available.CrmOpportunitySchema) && 'customer_id' in shape(available.CrmOpportunityFiltersSchema)
  return { customer, crm }
}

export function journeySubscriptionIds(customerId: number, subscriptions: readonly { id: number; customer: { id: number } }[]): number[] {
  return [...new Set(subscriptions.filter(subscription => subscription.customer.id === customerId).map(subscription => subscription.id))].sort((a, b) => a - b)
}
