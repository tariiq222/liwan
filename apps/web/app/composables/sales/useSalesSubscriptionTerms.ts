import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { SalesOrderSubscriptionPutSchema, SalesOrderSubscriptionSchema, type SalesOrderSubscription, type SalesOrderSubscriptionPut } from '@liwan/contracts'
import { salesKeys } from './salesKeys'

/** Query key of one quotation's subscription terms (`liwan_sales_subscriptions`). */
export const salesSubscriptionTermsKey = (id: number) => ['sales', 'order', id, 'subscription'] as const

const termsPath = (id: number) => `/api/v1/sales/orders/${id}/subscription`

/**
 * Subscription terms of a sales document (`GET /api/v1/sales/orders/<id>/subscription`).
 * Callers enable it only with `sales.read` and `subscriptions.read` and both features on; a 403 or 404 resolves to
 * `null` so the page renders no section and no error when the bridge is closed or absent.
 */
export function useSalesSubscriptionTerms(id: MaybeRefOrGetter<number | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery<SalesOrderSubscription | null>({
    queryKey: computed(() => salesSubscriptionTermsKey(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id) && Boolean(toValue(enabled))),
    queryFn: async () => {
      try {
        return await $api(termsPath(toValue(id)!), { schema: SalesOrderSubscriptionSchema })
      } catch (error) {
        const status = (error as { status?: unknown } | null)?.status
        if (status === 403 || status === 404) return null
        throw error
      }
    },
  })
}

/** Saves subscription terms on an editable draft (`PUT`) and invalidates the order query. */
export function useSetSalesSubscriptionTerms() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, terms }: { id: number; terms: SalesOrderSubscriptionPut }) =>
      $api(termsPath(id), { method: 'PUT', body: SalesOrderSubscriptionPutSchema.parse(terms), schema: SalesOrderSubscriptionSchema }),
    onSuccess: async (saved, { id }) => {
      qc.setQueryData(salesSubscriptionTermsKey(id), saved)
      await qc.invalidateQueries({ queryKey: salesKeys.detail(id), exact: true })
    },
    onError: async (_failure, { id }) => {
      await qc.invalidateQueries({ queryKey: salesKeys.detail(id), exact: true })
    },
  })
}

/** Clears subscription terms from an editable draft (`DELETE`) and invalidates the order query. */
export function useClearSalesSubscriptionTerms() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(termsPath(id), { method: 'DELETE', schema: SalesOrderSubscriptionSchema }),
    onSuccess: async (saved, id) => {
      qc.setQueryData(salesSubscriptionTermsKey(id), saved)
      await qc.invalidateQueries({ queryKey: salesKeys.detail(id), exact: true })
    },
    onError: async (_failure, id) => {
      await qc.invalidateQueries({ queryKey: salesKeys.detail(id), exact: true })
    },
  })
}
