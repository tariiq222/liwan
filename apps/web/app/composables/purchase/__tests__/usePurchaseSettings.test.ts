import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { PurchaseSettingsSchema } from '@liwan/contracts'
import { useCreateDefaultPurchaseProcess } from '../usePurchaseSettings'

const { setQueryData, invalidateQueries } = vi.hoisted(() => ({ setQueryData: vi.fn(), invalidateQueries: vi.fn() }))
vi.mock('@tanstack/vue-query', () => ({
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({ setQueryData, invalidateQueries }),
}))
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

describe('default purchase approval process', () => {
  it('parses and returns the settings answer and replaces that company cache', async () => {
    const saved = { revision: 2, approval: { process: { id: 8 }, ready: true } }
    const $api = vi.fn().mockResolvedValue(saved)
    vi.stubGlobal('useApi', () => ({ $api }))
    vi.stubGlobal('useMe', () => ({ me: ref({ company: { id: 3 } }) }))
    const mutation = useCreateDefaultPurchaseProcess() as unknown as { mutationFn: () => Promise<unknown> }
    expect(await mutation.mutationFn()).toBe(saved)
    expect($api).toHaveBeenCalledWith('/api/v1/purchase/settings/approval/default-process', { method: 'POST', schema: PurchaseSettingsSchema })
    expect(setQueryData).toHaveBeenCalledWith(['purchase', 'settings', { companyId: 3 }], saved)
  })
})
