import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import type { Product } from '@liwan/contracts'
import { hasFeature } from '../../modules/registry'

/**
 * Whether the product form offers the «track inventory» switch (for goods): a saved product when its `track_inventory`
 * key is present (the server omits it while the tenant has no inventory), a new product while the tenant's inventory
 * feature is writable. Without inventory the key is never sent and every product stays non-storable.
 */
export function inventoryTrackingOffered(product: Pick<Product, 'track_inventory'> | null | undefined, inventoryWritable: boolean): boolean {
  return product ? product.track_inventory !== undefined && inventoryWritable : inventoryWritable
}

export function useProductInventoryOffered(product: MaybeRefOrGetter<Pick<Product, 'track_inventory'> | null | undefined>) {
  const { me } = useMe()
  return computed(() => inventoryTrackingOffered(toValue(product), hasFeature(me.value, 'inventory.enabled', true)))
}
