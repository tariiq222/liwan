import { computed, ref, type Ref } from 'vue'
import { keepPreviousData, useQuery } from '@tanstack/vue-query'
import { InventoryProductPickListSchema } from '@liwan/contracts'

export const INVENTORY_PRODUCT_PICK_ENDPOINT = '/api/v1/inventory/products/pick'

/** Stock variant searches stay apart from the priced product-template catalog cache. */
export function inventoryProductPickSearch(q: string) {
  const query = q.trim()
  return { key: ['inventory', 'products', 'pick', query] as const, query: { q: query || undefined, limit: 50 } }
}

export function useInventoryProductPick(q: Ref<string>, enabled: Ref<boolean> = ref(true)) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inventoryProductPickSearch(q.value).key),
    placeholderData: keepPreviousData,
    enabled,
    retry: false,
    queryFn: () => $api(INVENTORY_PRODUCT_PICK_ENDPOINT, { query: inventoryProductPickSearch(q.value).query, schema: InventoryProductPickListSchema }),
  })
}
