import { afterEach, describe, expect, it, vi } from 'vitest'
import * as subscriptions from '../useSubscriptions'
import { subscriptionsKeys } from '../subscriptionsKeys'
import { foundingSubscription } from '../../../../stories/subscriptions/subscriptionsFixtures'

const qc = { setQueryData: vi.fn(), invalidateQueries: vi.fn() }
vi.mock('@tanstack/vue-query', () => ({
  keepPreviousData: undefined, useQuery: vi.fn(), useQueryClient: () => qc, useMutation: (options: unknown) => options,
}))
interface Write { mutationFn: (args: unknown) => Promise<unknown>; onSuccess: (saved: { id: number }) => Promise<void> }
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

describe('subscription founding edit', () => {
  it('sends the observed revision and only the contact fields through the existing edit contract', async () => {
    const $api = vi.fn().mockResolvedValue({ ...foundingSubscription, id: 3 })
    vi.stubGlobal('useApi', () => ({ $api }))
    const edit = subscriptions.useEditSubscription() as unknown as Write
    const body = { admin_login: 'new@example.com', workspace_slug: 'new-name', reason: 'corrected before delivery', expected_revision: 5 }
    const saved = await edit.mutationFn({ id: 3, body })
    expect($api).toHaveBeenCalledWith('/api/v1/subscriptions/3', expect.objectContaining({ method: 'PATCH', body }))
    await edit.onSuccess(saved as { id: number })
    expect(qc.setQueryData).toHaveBeenCalledWith(subscriptionsKeys.detail(3), saved)
  })
  it('rejects missing revision and unrelated fields before sending', async () => {
    const $api = vi.fn()
    vi.stubGlobal('useApi', () => ({ $api }))
    const edit = subscriptions.useEditSubscription() as unknown as Write
    await expect(async () => edit.mutationFn({ id: 3, body: { admin_login: 'new@example.com', reason: 'correct' } })).rejects.toThrow()
    await expect(async () => edit.mutationFn({ id: 3, body: { admin_login: 'new@example.com', expected_revision: 2, reason: 'correct', price: 2 } })).rejects.toThrow()
    expect($api).not.toHaveBeenCalled()
  })
})
