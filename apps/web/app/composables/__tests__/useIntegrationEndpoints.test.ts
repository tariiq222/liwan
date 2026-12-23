import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  IntegrationDeliveryListSchema,
  IntegrationDeliverySchema,
  IntegrationEndpointListSchema,
  IntegrationEndpointSchema,
  IntegrationEndpointWithSecretSchema,
  IntegrationEventTypeListSchema,
} from '@liwan/contracts'

// vue-query is replaced by the options each composable hands it, so the request each one sends can be read and run.
const setQueryData = vi.fn()
const invalidateQueries = vi.fn()
const cancelQueries = vi.fn()
vi.mock('@tanstack/vue-query', () => ({
  useQuery: (options: unknown) => options,
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({ setQueryData, invalidateQueries, cancelQueries }),
}))

const $api = vi.fn()
const {
  integrationEndpointKeys,
  useCreateIntegrationEndpoint,
  useDeleteIntegrationEndpoint,
  useIntegrationDeliveries,
  useIntegrationEndpoints,
  useIntegrationEventTypes,
  useRedeliverIntegrationDelivery,
  useRotateIntegrationEndpoint,
  useUpdateIntegrationEndpoint,
} = await import('../useIntegrationEndpoints')

type Options = { queryFn: () => Promise<unknown>; queryKey: unknown; enabled?: unknown; mutationFn: (args: unknown) => Promise<unknown>; onSuccess: (...args: unknown[]) => Promise<void> | void }
const as = (value: unknown) => value as Options

const endpoint = {
  id: 7, company_id: 1, name: 'نظام المحاسبة', url: 'https://a.example.com/e', event_types: ['finance.invoice.paid'],
  active: true, state: 'active', consecutive_failures: 0, last_success_at: null, disabled_at: null,
}
const SECRET = `whsec_${'a'.repeat(43)}`

beforeEach(() => {
  $api.mockReset()
  setQueryData.mockReset()
  invalidateQueries.mockReset()
  cancelQueries.mockReset()
  vi.stubGlobal('useApi', () => ({ $api }))
})

describe('endpoint reads', () => {
  it('reads the endpoints and the event types under their contract schemas, only while enabled', async () => {
    const list = as(useIntegrationEndpoints(() => false))
    await list.queryFn()
    expect($api).toHaveBeenCalledWith('/api/v1/integrations/endpoints', { schema: IntegrationEndpointListSchema })
    expect(list.queryKey).toEqual(integrationEndpointKeys.all)
    expect(typeof list.enabled).toBe('function')
    await as(useIntegrationEventTypes()).queryFn()
    expect($api).toHaveBeenCalledWith('/api/v1/integrations/event-types', { schema: IntegrationEventTypeListSchema })
  })

  it('reads a page of the delivery log with its filters as limit and offset', async () => {
    const filters = { endpoint_id: 7, event_id: '3f2b8c4e-1d5a-4e7b-9c3a-2b6d8e0f1a47', status: 'failed' as const, page: 3 }
    const query = as(useIntegrationDeliveries(filters))
    await query.queryFn()
    expect($api).toHaveBeenCalledWith('/api/v1/integrations/deliveries', {
      query: { endpoint_id: 7, event_id: filters.event_id, status: 'failed', limit: 20, offset: 40 },
      schema: IntegrationDeliveryListSchema,
    })
  })
})

describe('endpoint writes', () => {
  it('creates, updates, rotates, deletes and redelivers through the right route and schema', async () => {
    await as(useCreateIntegrationEndpoint()).mutationFn({ name: 'x', url: 'https://a.example.com', event_types: ['finance.invoice.paid'] })
    expect($api).toHaveBeenLastCalledWith('/api/v1/integrations/endpoints', { method: 'POST', body: expect.objectContaining({ name: 'x' }), schema: IntegrationEndpointWithSecretSchema })
    await as(useUpdateIntegrationEndpoint()).mutationFn({ id: 7, body: { active: false } })
    expect($api).toHaveBeenLastCalledWith('/api/v1/integrations/endpoints/7', { method: 'PATCH', body: { active: false }, schema: IntegrationEndpointSchema })
    await as(useRotateIntegrationEndpoint()).mutationFn(7)
    expect($api).toHaveBeenLastCalledWith('/api/v1/integrations/endpoints/7/rotate', { method: 'POST', body: {}, schema: IntegrationEndpointWithSecretSchema })
    await as(useDeleteIntegrationEndpoint()).mutationFn(7)
    expect($api).toHaveBeenLastCalledWith('/api/v1/integrations/endpoints/7', { method: 'DELETE' })
    await as(useRedeliverIntegrationDelivery()).mutationFn(12)
    expect($api).toHaveBeenLastCalledWith('/api/v1/integrations/deliveries/12/redeliver', { method: 'POST', body: {}, schema: IntegrationDeliverySchema })
  })

  it('puts only the endpoint, never the secret, into the cache after a create or a rotation', async () => {
    for (const hook of [useCreateIntegrationEndpoint, useRotateIntegrationEndpoint]) {
      setQueryData.mockReset()
      await as(hook()).onSuccess({ endpoint, secret: SECRET })
      expect(cancelQueries).toHaveBeenCalledWith({ queryKey: integrationEndpointKeys.all })
      const update = setQueryData.mock.calls[0]![1] as (list: unknown) => { items: { id: number }[]; total: number }
      const stored = update({ items: [], total: 0 })
      expect(stored).toEqual({ items: [endpoint], total: 1 })
      expect(JSON.stringify(stored)).not.toContain(SECRET)
      expect(update({ items: [{ ...endpoint, name: 'قديم' }], total: 1 })).toEqual({ items: [endpoint], total: 1 })
    }
  })

  it('removes a deleted endpoint from the cache and reads the log again; a switch also reads the log again', async () => {
    await as(useDeleteIntegrationEndpoint()).onSuccess(undefined, 7)
    const remove = setQueryData.mock.calls[0]![1] as (list: unknown) => unknown
    expect(remove({ items: [endpoint], total: 1 })).toEqual({ items: [], total: 0 })
    expect(remove(undefined)).toBeUndefined()
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: integrationEndpointKeys.deliveries })
    invalidateQueries.mockReset()
    await as(useUpdateIntegrationEndpoint()).onSuccess({ ...endpoint, state: 'disabled', active: false })
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: integrationEndpointKeys.deliveries })
  })

  it('reads the log and the endpoints again after a redeliver, whose counters change', async () => {
    await as(useRedeliverIntegrationDelivery()).onSuccess()
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: integrationEndpointKeys.deliveries })
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: integrationEndpointKeys.all })
  })
})
