import { beforeEach, describe, expect, it, vi } from 'vitest'
import { SalesOrderSubscriptionSchema } from '@liwan/contracts'
import { ApiError } from '../../useApi'

const setQueryData = vi.fn()
const invalidateQueries = vi.fn()
vi.mock('@tanstack/vue-query', () => ({
  useQuery: (options: unknown) => options,
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({ setQueryData, invalidateQueries }),
}))

const $api = vi.fn()
const {
  salesSubscriptionTermsKey,
  useSalesSubscriptionTerms,
  useSetSalesSubscriptionTerms,
  useClearSalesSubscriptionTerms,
} = await import('../useSalesSubscriptionTerms')

type QueryOptions = {
  queryFn: () => Promise<unknown>
  queryKey: { value: readonly unknown[] }
  enabled: { value: boolean }
}
type MutationOptions<Args, Result> = {
  mutationFn: (args: Args) => Promise<Result>
  onSuccess: (saved: Result, args: Args) => Promise<void>
  onError: (failure: unknown, args: Args) => Promise<void>
}

beforeEach(() => {
  $api.mockReset()
  setQueryData.mockReset()
  invalidateQueries.mockReset()
  vi.stubGlobal('useApi', () => ({ $api }))
})

describe('useSalesSubscriptionTerms', () => {
  it('reads terms under the contract schema and respects id and enabled', async () => {
    const answer = { terms: null, problem: null, subscription: null }
    $api.mockResolvedValueOnce(answer)
    const query = useSalesSubscriptionTerms(7, true) as unknown as QueryOptions
    expect(query.queryKey.value).toEqual(salesSubscriptionTermsKey(7))
    expect(query.enabled.value).toBe(true)
    await expect(query.queryFn()).resolves.toBe(answer)
    expect($api).toHaveBeenCalledWith('/api/v1/sales/orders/7/subscription', { schema: SalesOrderSubscriptionSchema })

    expect((useSalesSubscriptionTerms(null, true) as unknown as QueryOptions).enabled.value).toBe(false)
    expect((useSalesSubscriptionTerms(7, false) as unknown as QueryOptions).enabled.value).toBe(false)
  })

  it('resolves to null without throwing on 403 or 404, and rethrows other errors', async () => {
    const query = useSalesSubscriptionTerms(7, true) as unknown as QueryOptions
    $api.mockRejectedValueOnce(new ApiError(403, 'forbidden', 'no'))
    await expect(query.queryFn()).resolves.toBeNull()
    $api.mockRejectedValueOnce(new ApiError(404, 'not_found', 'missing'))
    await expect(query.queryFn()).resolves.toBeNull()
    const serverDown = new ApiError(500, 'unavailable', 'down')
    $api.mockRejectedValueOnce(serverDown)
    await expect(query.queryFn()).rejects.toBe(serverDown)
  })
})

describe('useSetSalesSubscriptionTerms and useClearSalesSubscriptionTerms', () => {
  it('validates and PUTs terms, updates the cache, and invalidates the order query', async () => {
    const saved = { terms: null, problem: null, subscription: null }
    $api.mockResolvedValueOnce(saved)
    const set = useSetSalesSubscriptionTerms() as unknown as MutationOptions<{ id: number; terms: Record<string, unknown> }, typeof saved>
    await set.mutationFn({
      id: 7,
      terms: { cycle: 'monthly', founding_ends_on: '2027-01-15', admin_name: ' Sara ', admin_login: 'sara@example.com', workspace_slug: ' Al-Nakheel ' },
    })
    expect($api).toHaveBeenCalledWith('/api/v1/sales/orders/7/subscription', {
      method: 'PUT',
      body: { cycle: 'monthly', founding_ends_on: '2027-01-15', admin_name: 'Sara', admin_login: 'sara@example.com', workspace_slug: 'al-nakheel' },
      schema: SalesOrderSubscriptionSchema,
    })

    await set.onSuccess(saved, { id: 7, terms: {} })
    expect(setQueryData).toHaveBeenCalledWith(salesSubscriptionTermsKey(7), saved)
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['sales', 'order', 7], exact: true })

    invalidateQueries.mockReset()
    await set.onError(new Error('refused'), { id: 7, terms: {} })
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['sales', 'order', 7], exact: true })
  })

  it('rejects an invalid PUT body before calling the API', async () => {
    const set = useSetSalesSubscriptionTerms() as unknown as MutationOptions<{ id: number; terms: Record<string, unknown> }, unknown>
    await expect((async () => set.mutationFn({
      id: 7,
      terms: { cycle: 'monthly', founding_ends_on: '2027-01-15', admin_name: ' ', admin_login: 'bad' },
    }))()).rejects.toThrow()
    expect($api).not.toHaveBeenCalled()
  })

  it('DELETEs terms, updates the cache, and invalidates the order query', async () => {
    const cleared = { terms: null, problem: null, subscription: null }
    $api.mockResolvedValueOnce(cleared)
    const clear = useClearSalesSubscriptionTerms() as unknown as MutationOptions<number, typeof cleared>
    await clear.mutationFn(7)
    expect($api).toHaveBeenCalledWith('/api/v1/sales/orders/7/subscription', {
      method: 'DELETE',
      schema: SalesOrderSubscriptionSchema,
    })

    await clear.onSuccess(cleared, 7)
    expect(setQueryData).toHaveBeenCalledWith(salesSubscriptionTermsKey(7), cleared)
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['sales', 'order', 7], exact: true })

    invalidateQueries.mockReset()
    await clear.onError(new Error('refused'), 7)
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['sales', 'order', 7], exact: true })
  })
})
