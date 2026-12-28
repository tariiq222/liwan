import { CustomerListSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadCustomerCounts(api: AppSearchApi) {
  const result = await api('/api/v1/customers', { query: { limit: 1 }, schema: CustomerListSchema })
  return { customers: result.total }
}
