import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  IntegrationDeliveryListSchema,
  IntegrationDeliverySchema,
  IntegrationEndpointListSchema,
  IntegrationEndpointSchema,
  IntegrationEndpointWithSecretSchema,
  IntegrationEventTypeListSchema,
  type IntegrationDelivery,
  type IntegrationDeliveryStatus,
  type IntegrationEndpoint,
  type IntegrationEndpointCreate,
  type IntegrationEndpointList,
  type IntegrationEndpointUpdate,
  type IntegrationEndpointWithSecret,
} from '@liwan/contracts'

export const DELIVERY_PAGE_SIZE = 20

export const integrationEndpointKeys = {
  all: ['integrations', 'endpoints'] as const,
  eventTypes: ['integrations', 'event-types'] as const,
  deliveries: ['integrations', 'deliveries'] as const,
}

export interface DeliveryFilters {
  endpoint_id?: number
  event_id?: string
  status?: IntegrationDeliveryStatus
  page: number
}

export function useIntegrationEndpoints(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: integrationEndpointKeys.all,
    enabled,
    queryFn: () => $api('/api/v1/integrations/endpoints', { schema: IntegrationEndpointListSchema }),
    retry: false,
  })
}

/** The event types the installed applications register for the company's open features, grouped by owner in the form. */
export function useIntegrationEventTypes(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: integrationEndpointKeys.eventTypes,
    enabled,
    queryFn: () => $api('/api/v1/integrations/event-types', { schema: IntegrationEventTypeListSchema }),
    retry: false,
  })
}

/** The delivery log, newest first; it needs integrations.log.read, so the caller enables it for a holder only. */
export function useIntegrationDeliveries(filters: MaybeRefOrGetter<DeliveryFilters>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => [...integrationEndpointKeys.deliveries, 'list', toValue(filters)] as const),
    enabled,
    queryFn: () => {
      const { endpoint_id, event_id, status, page } = toValue(filters)
      return $api('/api/v1/integrations/deliveries', {
        query: { endpoint_id, event_id, status, limit: DELIVERY_PAGE_SIZE, offset: (page - 1) * DELIVERY_PAGE_SIZE },
        schema: IntegrationDeliveryListSchema,
      })
    },
    retry: false,
  })
}

// The server's answer replaces the cached endpoint in the list. An older read still in flight is cancelled first, so it
// cannot bring the previous state back over the answer. The one-time secret is never put in the cache: only `endpoint` is.
function useStoreEndpoint() {
  const qc = useQueryClient()
  return async (endpoint: IntegrationEndpoint) => {
    await qc.cancelQueries({ queryKey: integrationEndpointKeys.all })
    qc.setQueryData<IntegrationEndpointList | undefined>(integrationEndpointKeys.all, (list) => {
      if (!list) return list
      const known = list.items.some(item => item.id === endpoint.id)
      const items = known ? list.items.map(item => (item.id === endpoint.id ? endpoint : item)) : [endpoint, ...list.items]
      return { items, total: known ? list.total : list.total + 1 }
    })
  }
}

/** Create an endpoint. The answer is the only time its secret travels: the caller shows it once and never stores it. */
export function useCreateIntegrationEndpoint() {
  const { $api } = useApi()
  const store = useStoreEndpoint()
  return useMutation({
    mutationFn: (body: IntegrationEndpointCreate): Promise<IntegrationEndpointWithSecret> =>
      $api('/api/v1/integrations/endpoints', { method: 'POST', body, schema: IntegrationEndpointWithSecretSchema }),
    onSuccess: ({ endpoint }) => store(endpoint),
  })
}

/** Change the name, the address, the event types or the switch. Moving off `active` cancels the pending deliveries, so the log is read again. */
export function useUpdateIntegrationEndpoint() {
  const { $api } = useApi()
  const store = useStoreEndpoint()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id: number; body: IntegrationEndpointUpdate }): Promise<IntegrationEndpoint> =>
      $api(`/api/v1/integrations/endpoints/${id}`, { method: 'PATCH', body, schema: IntegrationEndpointSchema }),
    onSuccess: async (endpoint) => {
      await store(endpoint)
      await qc.invalidateQueries({ queryKey: integrationEndpointKeys.deliveries })
    },
  })
}

/** Replace the secret; the old one still signs for 24 hours beside the new one. The new secret shows once, like at create. */
export function useRotateIntegrationEndpoint() {
  const { $api } = useApi()
  const store = useStoreEndpoint()
  return useMutation({
    mutationFn: (id: number): Promise<IntegrationEndpointWithSecret> =>
      $api(`/api/v1/integrations/endpoints/${id}/rotate`, { method: 'POST', body: {}, schema: IntegrationEndpointWithSecretSchema }),
    onSuccess: ({ endpoint }) => store(endpoint),
  })
}

export function useDeleteIntegrationEndpoint() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api<void>(`/api/v1/integrations/endpoints/${id}`, { method: 'DELETE' }),
    onSuccess: async (_result, id) => {
      qc.setQueryData<IntegrationEndpointList | undefined>(integrationEndpointKeys.all, list => (list ? { items: list.items.filter(item => item.id !== id), total: Math.max(0, list.total - 1) } : list))
      await qc.invalidateQueries({ queryKey: integrationEndpointKeys.deliveries })
    },
  })
}

/** Send one logged event again to its endpoint now. The answer is the new log row (delivered or failed); the log and the endpoint's counters are read again. */
export function useRedeliverIntegrationDelivery() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number): Promise<IntegrationDelivery> =>
      $api(`/api/v1/integrations/deliveries/${id}/redeliver`, { method: 'POST', body: {}, schema: IntegrationDeliverySchema }),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: integrationEndpointKeys.deliveries }),
        qc.invalidateQueries({ queryKey: integrationEndpointKeys.all }),
      ])
    },
  })
}
