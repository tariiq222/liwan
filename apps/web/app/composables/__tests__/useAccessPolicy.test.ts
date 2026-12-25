import { createApp, effectScope, ref } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../useApi'
import { useAccessPolicy, useUpdateAccessPolicy } from '../useAccessPolicy'
import { useSupportAccess, useUpdateSupportAccess } from '../useSupportAccess'

const cleanups: Array<() => void> = []
afterEach(() => { for (const cleanup of cleanups.splice(0)) cleanup(); vi.unstubAllGlobals() })

// The server keeps one version for both cards of the team settings: each save raises it, and a stale one is a conflict.
function mountCards() {
  let revision = 1
  const saved = { self_grant: 'restricted', approval_settings: false }
  const api = vi.fn(async (path: string, options: { method?: string; body?: Record<string, unknown> }) => {
    if (options.method === 'PATCH') {
      const { expected_version, ...values } = options.body!
      if (expected_version !== `p1-v${revision}`) throw new ApiError(409, 'conflict', 'stale')
      Object.assign(saved, values)
      revision += 1
    }
    const version = `p1-v${revision}`
    return path.endsWith('/policy') ? { self_grant: saved.self_grant, version } : { approval_settings: saved.approval_settings, version }
  })
  vi.stubGlobal('useApi', () => ({ $api: api }))
  vi.stubGlobal('useMe', () => ({ me: ref({ id: 7, company: { id: 3 } }) }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const vue = createApp({ render: () => null })
  vue.use(VueQueryPlugin, { queryClient: client })
  const scope = effectScope()
  const cards = vue.runWithContext(() => scope.run(() => ({
    policy: useAccessPolicy(true), support: useSupportAccess(true), savePolicy: useUpdateAccessPolicy(), saveSupport: useUpdateSupportAccess(),
  }))!)
  cleanups.push(() => { scope.stop(); client.clear() })
  return cards
}

describe('the access policy and the support access settings share one version', () => {
  it('saves either card right after the other without a conflict', async () => {
    const { policy, support, savePolicy, saveSupport } = mountCards()
    await vi.waitFor(() => expect([policy.data.value?.version, support.data.value?.version]).toEqual(['p1-v1', 'p1-v1']))

    await savePolicy.mutateAsync({ self_grant: 'allowed', expected_version: policy.data.value!.version })
    expect(support.data.value).toEqual({ approval_settings: false, version: 'p1-v2' })

    await saveSupport.mutateAsync({ approval_settings: true, expected_version: support.data.value!.version })
    expect(policy.data.value).toEqual({ self_grant: 'allowed', version: 'p1-v3' })

    await savePolicy.mutateAsync({ self_grant: 'restricted', expected_version: policy.data.value!.version })
    expect([policy.data.value?.version, support.data.value?.version]).toEqual(['p1-v4', 'p1-v4'])
  })
})
