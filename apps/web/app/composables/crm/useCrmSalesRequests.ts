import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { CrmSalesRequestListSchema, CrmSalesRequestSchema } from '@liwan/contracts'

const key = ['crm', 'sales-requests'] as const

export function useCrmSalesRequests(page: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  const { can } = useAccess()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => [...key, toValue(page)]),
    enabled: computed(() => !!me.value && can('crm.leads.read') && can('crm.leads.assign')),
    queryFn: () => $api('/api/v1/crm/sales-requests', { query: { limit: 20, offset: (toValue(page) - 1) * 20 }, schema: CrmSalesRequestListSchema }),
  })
}

export function useReviewCrmSalesRequest() {
  const { $api } = useApi()
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(`/api/v1/crm/sales-requests/${id}/review`, { method: 'POST', body: {}, schema: CrmSalesRequestSchema }),
    onSuccess: () => client.invalidateQueries({ queryKey: key }),
  })
}
