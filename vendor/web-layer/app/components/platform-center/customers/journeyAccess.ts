import { profileAuthorizationError } from './profileData.ts'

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

/** A refused source invalidates the aggregate, including successful or concurrently finishing earlier reads. */
export function createJourneyCollector(snapshot: { sources: unknown[]; failures: string[]; ownershipComplete: boolean; crmComplete: boolean }, signal: AbortSignal) {
  let authorizationRefusal: unknown
  const clear = () => {
    snapshot.sources.length = 0
    snapshot.failures.length = 0
    snapshot.ownershipComplete = false
    snapshot.crmComplete = false
  }
  return async (name: string, action: () => Promise<void>) => {
    if (authorizationRefusal !== undefined) throw authorizationRefusal
    try {
      await action()
      if (authorizationRefusal !== undefined) { clear(); throw authorizationRefusal }
    } catch (error) {
      if (profileAuthorizationError(error)) { authorizationRefusal = error; clear(); throw error }
      if (authorizationRefusal !== undefined) { clear(); throw authorizationRefusal }
      if (signal.aborted) throw error
      snapshot.failures.push(name)
    }
  }
}

/** Vue Query retains a previous successful value on refetch error; denied data is never admitted from that cache. */
export function journeySnapshotCurrent<T extends { customerId: number; accessKey: string }>(snapshot: T | undefined, customerId: number, accessKey: string, error: unknown): T | undefined {
  return !profileAuthorizationError(error) && snapshot?.customerId === customerId && snapshot.accessKey === accessKey ? snapshot : undefined
}
