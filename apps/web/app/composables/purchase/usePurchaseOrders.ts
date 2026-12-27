import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { PurchaseOrderListSchema, PurchaseOrderSchema, type PurchaseOrder, type PurchaseOrderActions, type PurchaseOrderCreate, type PurchaseOrderPatch, type PurchaseReceive } from '@liwan/contracts'
import { purchaseApiQuery, type PurchaseListState } from './purchaseListParams'
import { purchaseOrderKeys } from './purchaseOrderKeys'

/** The moves of the record page that carry only the revision read; each is the name of its flag in `order.actions`. */
export const PURCHASE_TRANSITIONS = ['submit_approval', 'withdraw_approval', 'approve', 'confirm', 'cancel'] as const satisfies readonly (keyof PurchaseOrderActions)[]
export type PurchaseTransition = typeof PURCHASE_TRANSITIONS[number]
const TRANSITION_PATH: Record<PurchaseTransition, string> = {
  submit_approval: 'submit-approval',
  withdraw_approval: 'approval/withdraw',
  approve: 'approval/approve',
  confirm: 'confirm',
  cancel: 'cancel',
}

export function usePurchaseOrders(state: MaybeRefOrGetter<PurchaseListState>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => purchaseOrderKeys.list(toValue(state))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/purchase/orders', { query: purchaseApiQuery(toValue(state)), schema: PurchaseOrderListSchema }),
  })
}

export function usePurchaseOrder(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => purchaseOrderKeys.detail(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: () => $api(`/api/v1/purchase/orders/${toValue(id)}`, { schema: PurchaseOrderSchema }),
  })
}

/**
 * Every write answers the order as saved: it replaces the record's cache entry, and the lists refetch. The mutation stays
 * pending until the server answers, so a move button cannot be pressed twice. A refused write on an existing order
 * refetches it, so its actions and revision show what the server now allows.
 */
function usePurchaseWrite<Args>(send: (api: ReturnType<typeof useApi>['$api'], args: Args) => Promise<PurchaseOrder>, target?: (args: Args) => number) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (args: Args) => send($api, args),
    onSuccess: async (saved) => {
      qc.setQueryData(purchaseOrderKeys.detail(saved.id), saved)
      await qc.invalidateQueries({ queryKey: purchaseOrderKeys.all, predicate: query => query.queryKey[1] === 'list' })
    },
    onError: async (_failure, args) => {
      if (target) await qc.invalidateQueries({ queryKey: purchaseOrderKeys.detail(target(args)) })
    },
  })
}

export const useCreatePurchaseOrder = () => usePurchaseWrite<PurchaseOrderCreate>(
  (api, body) => api('/api/v1/purchase/orders', { method: 'POST', body, schema: PurchaseOrderSchema }),
)

export const useUpdatePurchaseOrder = () => usePurchaseWrite<{ id: number; patch: PurchaseOrderPatch }>(
  (api, { id, patch }) => api(`/api/v1/purchase/orders/${id}`, { method: 'PATCH', body: patch, schema: PurchaseOrderSchema }),
  ({ id }) => id,
)

export const usePurchaseTransition = () => usePurchaseWrite<{ id: number; transition: PurchaseTransition; revision: number }>(
  (api, { id, transition, revision }) => api(`/api/v1/purchase/orders/${id}/${TRANSITION_PATH[transition]}`, { method: 'POST', body: { revision }, schema: PurchaseOrderSchema }),
  ({ id }) => id,
)

/** A rejection always carries its comment, which the creator reads. */
export const useRejectPurchaseOrder = () => usePurchaseWrite<{ id: number; revision: number; comment: string }>(
  (api, { id, revision, comment }) => api(`/api/v1/purchase/orders/${id}/approval/reject`, { method: 'POST', body: { revision, comment }, schema: PurchaseOrderSchema }),
  ({ id }) => id,
)

export const useReceivePurchaseOrder = () => usePurchaseWrite<{ id: number; receipt: PurchaseReceive }>(
  (api, { id, receipt }) => api(`/api/v1/purchase/orders/${id}/receive`, { method: 'POST', body: receipt, schema: PurchaseOrderSchema }),
  ({ id }) => id,
)
