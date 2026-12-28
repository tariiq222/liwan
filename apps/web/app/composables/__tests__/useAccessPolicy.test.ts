import { createApp, effectScope, ref } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../useApi'
import { useAccessPolicy, useUpdateAccessPolicy } from '../useAccessPolicy'
import { useSupportAccess, useUpdateSupportAccess } from '../useSupportAccess'

const cleanups: Array<() => void> = []
afterEach(() => { for (const cleanup of cleanups.splice(0)) cleanup(); vi.unstubAllGlobals() })

// The support version includes the root access policy and tenant policy revisions; the cards refresh one another.
function mountCards() {
  let revision = 1
  let profileRevision = 1
  const saved = { self_grant: 'restricted', support_access_enabled: true, approval_settings: false }
  const api = vi.fn(async (path: string, options: { method?: string; body?: Record<string, unknown> }) => {
    if (options.method === 'PATCH') {
      const { expected_version, ...values } = options.body!
      const current = path.endsWith('/policy') ? `p1-v${revision}` : `p1-v${revision}-t1-v${profileRevision}`
      if (expected_version !== current) throw new ApiError(409, 'conflict', 'stale')
      if ('support_access_enabled' in values && values.support_access_enabled !== saved.support_access_enabled) profileRevision += 1
      if ('self_grant' in values || ('approval_settings' in values && values.approval_settings !== saved.approval_settings)) revision += 1
      Object.assign(saved, values)
    }
    const version = `p1-v${revision}`
    return path.endsWith('/policy') ? { self_grant: saved.self_grant, version } : { support_access_enabled: saved.support_access_enabled, approval_settings: saved.approval_settings, version: `${version}-t1-v${profileRevision}` }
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

describe('the access policy and support settings refresh their independent versions', () => {
  it('saves either card right after the other without a conflict', async () => {
    const { policy, support, savePolicy, saveSupport } = mountCards()
    await vi.waitFor(() => expect([policy.data.value?.version, support.data.value?.version]).toEqual(['p1-v1', 'p1-v1-t1-v1']))

    await savePolicy.mutateAsync({ self_grant: 'allowed', expected_version: policy.data.value!.version })
    expect(support.data.value).toEqual({ support_access_enabled: true, approval_settings: false, version: 'p1-v2-t1-v1' })

    await saveSupport.mutateAsync({ support_access_enabled: true, approval_settings: true, expected_version: support.data.value!.version })
    expect(policy.data.value).toEqual({ self_grant: 'allowed', version: 'p1-v3' })

    await saveSupport.mutateAsync({ support_access_enabled: false, approval_settings: true, expected_version: support.data.value!.version })
    expect(support.data.value?.version).toBe('p1-v3-t1-v2')
    expect(policy.data.value?.version).toBe('p1-v3')

    await savePolicy.mutateAsync({ self_grant: 'restricted', expected_version: policy.data.value!.version })
    expect([policy.data.value?.version, support.data.value?.version]).toEqual(['p1-v4', 'p1-v4-t1-v2'])
  })
})
