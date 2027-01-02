import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { PaymentOrderDetailSchema, PaymentOrderListSchema, PaymentRefundCreateSchema, type PaymentRefundCreate } from '@liwan/contracts'
import { canReach } from '../utils/accessPolicy'
import { ApiError } from './useApi'
import type { PaymentOrderListParams } from './paymentOrders'

const ORDERS_PATH = '/api/v1/payments/orders'
const ORDERS_READ = 'payments.orders.read'

/** The orders belong to the current company, so each company keeps its own cache entries. */
export const paymentOrderKeys = {
  company: (companyId: number | undefined) => ['payments', 'orders', { companyId }] as const,
  lists: (companyId: number | undefined) => [...paymentOrderKeys.company(companyId), 'list'] as const,
  list: (companyId: number | undefined, params: PaymentOrderListParams) => [...paymentOrderKeys.lists(companyId), params] as const,
  detail: (companyId: number | undefined, id: number | null) => [...paymentOrderKeys.company(companyId), 'detail', id] as const,
}

export function usePaymentOrders(params: MaybeRefOrGetter<PaymentOrderListParams>) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => paymentOrderKeys.list(me.value?.company.id, toValue(params))),
    enabled: computed(() => canReach(me.value, ORDERS_READ)),
    queryFn: () => $api(ORDERS_PATH, { query: { ...toValue(params) }, schema: PaymentOrderListSchema }),
    retry: false,
  })
}

export function usePaymentOrder(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => paymentOrderKeys.detail(me.value?.company.id, toValue(id))),
    enabled: computed(() => !!toValue(id) && canReach(me.value, ORDERS_READ)),
    queryFn: () => $api(`${ORDERS_PATH}/${toValue(id)}`, { schema: PaymentOrderDetailSchema }),
    retry: false,
  })
}

/** The body the contract accepts, or the 422 the server would answer, on the same field. */
function checkedRefund(refund: PaymentRefundCreate): PaymentRefundCreate {
  const parsed = PaymentRefundCreateSchema.safeParse(refund)
  if (parsed.success) return parsed.data
  const issue = parsed.error.issues[0]
  throw new ApiError(422, 'invalid', issue?.message ?? 'invalid refund', issue?.path[0]?.toString())
}

/**
 * Records a refund the tenant already made at its gateway. One call sends one request: it is never retried, nor held while
 * offline to leave later. The server's answer replaces the cached order (an older read in flight is cancelled first) and the
 * lists go stale; after any failure the order is read again, so the page shows what the server holds now.
 */
export function useRecordPaymentRefund() {
  const { $api } = useApi()
  const { me } = useMe()
  const qc = useQueryClient()
  return useMutation({
    retry: false,
    networkMode: 'always',
    onMutate: () => ({ companyId: me.value?.company.id }),
    mutationFn: async ({ id, refund }: { id: number; refund: PaymentRefundCreate }) =>
      $api(`${ORDERS_PATH}/${id}/refunds`, { method: 'POST', body: checkedRefund(refund), schema: PaymentOrderDetailSchema }),
    onSuccess: async (order, { id }, { companyId }) => {
      const key = paymentOrderKeys.detail(companyId, id)
      await qc.cancelQueries({ queryKey: key, exact: true })
      qc.setQueryData(key, order)
      await qc.invalidateQueries({ queryKey: paymentOrderKeys.lists(companyId) })
    },
    // Not awaited: the failure shows at once, even when the network that lost the answer also holds this read.
    onError: (_failure, _refund, context) => {
      void qc.invalidateQueries({ queryKey: paymentOrderKeys.company(context?.companyId) })
    },
  })
}
