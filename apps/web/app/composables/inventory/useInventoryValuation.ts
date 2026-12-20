import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { InventoryClosingPostSchema, InventoryClosingPreviewSchema, InventoryValuationStateSchema, type InventoryClosingBody } from '@liwan/contracts'
import { inventoryKeys } from './inventoryKeys'

const API = '/api/v1/inventory/valuation'

/** Where the valuation stands: the two methods, what blocks a real-time start, what holds stock and the working company's closing. */
export function useInventoryValuationState(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => inventoryKeys.valuation(me.value?.company?.id)),
    enabled: computed(() => toValue(enabled) && !!me.value),
    queryFn: () => $api(API, { schema: InventoryValuationStateSchema }),
  })
}

/** The lines a closing at `date` would post, with the digest the post must repeat. */
export function useInventoryClosingPreview(date: MaybeRefOrGetter<string>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => inventoryKeys.closingPreview(me.value?.company?.id, toValue(date))),
    enabled: computed(() => toValue(enabled) && !!me.value),
    queryFn: () => $api(`${API}/closing-preview`, { query: { date: toValue(date) }, schema: InventoryClosingPreviewSchema }),
  })
}

/** Posts the previewed closing; a posted closing changes the state and every preview, so both are read again. */
export function usePostInventoryClosing() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: InventoryClosingBody) => {
      const posted = await $api(`${API}/closing`, { method: 'POST', body, schema: InventoryClosingPostSchema })
      await qc.invalidateQueries({ queryKey: inventoryKeys.valuationAll })
      return posted
    },
  })
}
