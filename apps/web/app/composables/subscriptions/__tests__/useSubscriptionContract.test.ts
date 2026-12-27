import { createApp, effectScope } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SubscriptionContractSchema } from '@liwan/contracts'
import { canReach, type AccessIdentity } from '../../../utils/accessPolicy'
import { ApiError } from '../../useApi'
import { signedContract } from '../../../../stories/subscriptions/subscriptionsFixtures'
import {
  isContractHiddenError,
  subscriptionContractKey,
  subscriptionContractPdfPath,
  useSubscriptionContract,
  useSubscriptionContractAccess,
} from '../useSubscriptionContract'

const cleanups: Array<() => void> = []
afterEach(() => {
  for (const cleanup of cleanups.splice(0)) cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

function identity(capabilities: string[], readableFeatures: string[] = ['sales.enabled', 'subscriptions.enabled']): AccessIdentity {
  return {
    capabilities,
    platform: { readable_features: readableFeatures, writable_features: readableFeatures },
  }
}

function mountContract(id: number | null, user: AccessIdentity, $api: ReturnType<typeof vi.fn>) {
  vi.stubGlobal('useApi', () => ({ $api }))
  vi.stubGlobal('useAccess', () => ({ can: (capability: string) => canReach(user, capability) }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const vue = createApp({ render: () => null })
  vue.use(VueQueryPlugin, { queryClient: client })
  const scope = effectScope()
  const result = vue.runWithContext(() => scope.run(() => {
    const access = useSubscriptionContractAccess()
    return { access, query: useSubscriptionContract(id, access) }
  })!)
  cleanups.push(() => { scope.stop(); client.clear() })
  return result
}

describe('useSubscriptionContract', () => {
  it('requests the contract with its schema when both capabilities and both features are on', async () => {
    const $api = vi.fn().mockResolvedValue(signedContract)
    const { access, query } = mountContract(1, identity(['sales.read', 'subscriptions.read']), $api)
    expect(access.value).toBe(true)
    await vi.waitFor(() => expect(query.data.value).toEqual(signedContract))
    expect($api).toHaveBeenCalledTimes(1)
    expect($api).toHaveBeenCalledWith('/api/v1/subscriptions/1/contract', expect.objectContaining({ schema: SubscriptionContractSchema }))
  })

  it.each([
    ['without sales.read', identity(['subscriptions.read'])],
    ['without subscriptions.read', identity(['sales.read'])],
    ['with sales feature off', identity(['sales.read', 'subscriptions.read'], ['subscriptions.enabled'])],
    ['with subscriptions feature off', identity(['sales.read', 'subscriptions.read'], ['sales.enabled'])],
  ])('makes no request %s', async (_label, user) => {
    const $api = vi.fn().mockResolvedValue(signedContract)
    const { access, query } = mountContract(1, user, $api)
    await Promise.resolve()
    expect(access.value).toBe(false)
    expect(query.fetchStatus.value).toBe('idle')
    expect($api).not.toHaveBeenCalled()
  })

  it('makes no request for a missing or invalid subscription id', async () => {
    const $api = vi.fn().mockResolvedValue(signedContract)
    const { query } = mountContract(null, identity(['sales.read', 'subscriptions.read']), $api)
    await Promise.resolve()
    expect(query.fetchStatus.value).toBe('idle')
    expect($api).not.toHaveBeenCalled()
  })

  it.each([
    [404, 'not_found'],
    [403, 'forbidden'],
  ])('resolves to null without an error on %i', async (status, code) => {
    const $api = vi.fn().mockRejectedValue(new ApiError(status, code, 'hidden'))
    const { query } = mountContract(1, identity(['sales.read', 'subscriptions.read']), $api)
    await vi.waitFor(() => expect(query.isSuccess.value).toBe(true))
    expect(query.data.value).toBeNull()
    expect(query.error.value).toBeNull()
    expect($api).toHaveBeenCalledTimes(1)
  })

  it('surfaces non-403/404 errors', async () => {
    const failure = new ApiError(503, 'unavailable', 'down')
    const $api = vi.fn().mockRejectedValue(failure)
    const { query } = mountContract(1, identity(['sales.read', 'subscriptions.read']), $api)
    await vi.waitFor(() => expect(query.isError.value).toBe(true))
    expect(query.error.value).toBe(failure)
  })

  it('builds the contract query key, PDF path and hidden-error predicate', () => {
    expect(subscriptionContractKey(7)).toEqual(['subscriptions', 'record', 7, 'contract'])
    expect(subscriptionContractPdfPath(7)).toBe('/api/v1/subscriptions/7/contract/pdf')
    expect(isContractHiddenError(new ApiError(404, 'not_found', 'missing'))).toBe(true)
    expect(isContractHiddenError(new ApiError(403, 'forbidden', 'closed'))).toBe(true)
    expect(isContractHiddenError(new ApiError(500, 'unavailable', 'boom'))).toBe(false)
  })
})
