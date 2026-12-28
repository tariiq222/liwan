import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { CustomerListSchema, CustomerSchema, TrackingHistoryPageSchema, type Customer, type CustomerCreate, type CustomerPatch } from '@liwan/contracts'
import { customerKeys, isCustomerListing } from './customerKeys'
import { CUSTOMER_PAGE_SIZE, customerApiQuery, type CustomerListState } from './customerListParams'

export type { Customer }

export const CUSTOMER_HISTORY_PAGE_SIZE = 10

export function useCustomers(state: MaybeRefOrGetter<CustomerListState>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => customerKeys.list(toValue(state))),
    placeholderData: keepPreviousData,
    queryFn: () => {
      const current = toValue(state)
      return $api('/api/v1/customers', {
        query: { ...customerApiQuery(current), limit: CUSTOMER_PAGE_SIZE, offset: (current.page - 1) * CUSTOMER_PAGE_SIZE },
        schema: CustomerListSchema,
      })
    },
  })
}

export function useCustomer(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => customerKeys.detail(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: () => $api(`/api/v1/customers/${toValue(id)}`, { schema: CustomerSchema }),
  })
}

/** One page of the changes of who is responsible for a customer, newest first. */
export function useCustomerHistory(id: MaybeRefOrGetter<number>, page: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => [...customerKeys.history(toValue(id)), toValue(page)]),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`/api/v1/customers/${toValue(id)}/history`, {
      query: { limit: CUSTOMER_HISTORY_PAGE_SIZE, offset: (toValue(page) - 1) * CUSTOMER_HISTORY_PAGE_SIZE },
      schema: TrackingHistoryPageSchema,
    }),
  })
}

/** Every write answers the customer as saved: it replaces the record's cache entry and refreshes its history, the lists and the picker. */
function useCustomerWrite<Args>(send: (api: ReturnType<typeof useApi>['$api'], args: Args) => Promise<Customer>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (args: Args) => send($api, args),
    onSuccess: async (saved) => {
      qc.setQueryData(customerKeys.detail(saved.id), saved)
      await Promise.all([
        qc.invalidateQueries({ queryKey: customerKeys.history(saved.id) }),
        qc.invalidateQueries({ queryKey: customerKeys.all, predicate: isCustomerListing }),
      ])
    },
  })
}

export const useCreateCustomer = () => useCustomerWrite<CustomerCreate>(
  (api, body) => api('/api/v1/customers', { method: 'POST', body, schema: CustomerSchema }),
)

export const useUpdateCustomer = () => useCustomerWrite<{ id: number; patch: CustomerPatch }>(
  (api, { id, patch }) => api(`/api/v1/customers/${id}`, { method: 'PATCH', body: patch, schema: CustomerSchema }),
)

export const useArchiveCustomer = () => useCustomerWrite<number>(
  (api, id) => api(`/api/v1/customers/${id}/archive`, { method: 'POST', schema: CustomerSchema }),
)

export const useRestoreCustomer = () => useCustomerWrite<number>(
  (api, id) => api(`/api/v1/customers/${id}/restore`, { method: 'POST', schema: CustomerSchema }),
)
