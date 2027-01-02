import { ProductListSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadProductCounts(api: AppSearchApi) {
  const result = await api('/api/v1/products', { query: { limit: 1 }, schema: ProductListSchema })
  return { products: result.total }
}
