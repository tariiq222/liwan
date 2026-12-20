import { useMutation, useQueryClient } from '@tanstack/vue-query'
import { SalesOrderSchema } from '@liwan/contracts'
import { salesKeys } from './salesKeys'

/**
 * Creates the deliveries of a confirmed staff order (`sales.orders.confirm` and `inventory.stock.manage`): inventory makes
 * a delivery order for the goods that have none yet, so a second call is refused as `nothing_to_deliver` and never repeats
 * one. The answer is the order whose `delivery` lists the new deliveries; it replaces the cached record, the lists refetch,
 * and so do the inventory lists (`['inventory']`: sales never imports another application's composables). A refused call
 * refetches the record, so the panel shows what the server now allows.
 */
export function useDeliverSalesOrder() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(`/api/v1/sales/orders/${id}/deliveries`, { method: 'POST', body: {}, schema: SalesOrderSchema }),
    onSuccess: async (saved) => {
      qc.setQueryData(salesKeys.detail(saved.id), saved)
      await qc.invalidateQueries({ queryKey: salesKeys.all, predicate: query => query.queryKey[1] === 'list' })
      await qc.invalidateQueries({ queryKey: ['inventory'] })
    },
    onError: async (_failure, id) => {
      await qc.invalidateQueries({ queryKey: salesKeys.detail(id) })
    },
  })
}
