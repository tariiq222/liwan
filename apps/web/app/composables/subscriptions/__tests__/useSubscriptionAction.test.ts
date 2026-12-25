import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../useApi'
import { subscriptionsKeys } from '../subscriptionsKeys'
import { useSubscriptionAction } from '../useSubscriptions'

const qc = { setQueryData: vi.fn(), invalidateQueries: vi.fn() }
vi.mock('@tanstack/vue-query', () => ({
  keepPreviousData: undefined,
  useQuery: vi.fn(),
  useQueryClient: () => qc,
  useMutation: (options: unknown) => options,
}))

interface Write { mutationFn: (args: unknown) => Promise<unknown>; onError: (failure: unknown, args: unknown) => Promise<void> }

afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

describe.each(['activate', 'cover'] as const)('useSubscriptionAction %s', (action) => {
  it('sends the shown period, and a refusal reloads the subscription without sending again', async () => {
    const refusal = new ApiError(409, 'conflict', 'x', undefined, { reason: 'period_changed', requested_period_start: '2026-12-01', requested_period_end: '2026-12-31', period_start: '2027-01-01', period_end: '2027-01-31' })
    const $api = vi.fn().mockRejectedValue(refusal)
    vi.stubGlobal('useApi', () => ({ $api }))
    const write = useSubscriptionAction() as unknown as Write
    const args = { id: 3, action, body: { reason: 'مدفوع نقدًا', period_start: '2026-12-01', period_end: '2026-12-31' } }
    await expect(write.mutationFn(args)).rejects.toBe(refusal)
    await write.onError(refusal, args)
    expect($api).toHaveBeenCalledTimes(1)
    expect($api).toHaveBeenCalledWith(`/api/v1/subscriptions/3/${action}`, expect.objectContaining({ method: 'POST', body: args.body }))
    expect(qc.invalidateQueries).toHaveBeenCalledWith({ queryKey: subscriptionsKeys.detail(3) })
  })
})
