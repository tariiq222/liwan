import { SubscriptionListSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadSubscriptionCounts(api: AppSearchApi) {
  const result = await api('/api/v1/subscriptions', { query: { limit: 1 }, schema: SubscriptionListSchema })
  return { subscriptions: result.total }
}
