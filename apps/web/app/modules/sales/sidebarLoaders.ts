import { SalesOrderListSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadSalesCounts(api: AppSearchApi) {
  const result = await api('/api/v1/sales/orders', { query: { limit: 1 }, schema: SalesOrderListSchema })
  return { sales: result.total }
}
