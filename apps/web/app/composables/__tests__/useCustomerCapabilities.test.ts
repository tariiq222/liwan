import { computed, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useCustomerCapabilities } from '../useSubscription'

// Plain vitest has no `@` alias: point the composable's alias imports at their real files.
vi.mock('@/utils/customerCapabilities', async () => import('../../utils/customerCapabilities'))
vi.mock('@/utils/subscription', async () => import('../../utils/subscription'))
vi.mock('@/utils/cardPayment', async () => import('../../utils/cardPayment'))
vi.mock('@/composables/setup/useSetupProgress', async () => import('../setup/useSetupProgress'))

const withMe = (me: Record<string, unknown>) => {
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useMe', () => ({ me: ref(me) }))
  return useCustomerCapabilities()
}
const admin = { capabilities: ['settings.subscription.manage', 'settings.company.vat.manage'] }
afterEach(() => vi.unstubAllGlobals())

describe('useCustomerCapabilities and workspace deletion', () => {
  it('keeps tenant.delete for the root company', () => {
    expect(withMe({ ...admin, is_root_company: true }).can('tenant.delete')).toBe(true)
  })
  it('drops the root company writes in a branch, keeping reads and branch quoting', () => {
    const { can } = withMe({ ...admin, is_root_company: false })
    expect(can('tenant.delete')).toBe(false)
    expect(can('subscription.manage')).toBe(false)
    expect(can('branches.manage')).toBe(true)
    expect(can('subscription.read')).toBe(true)
  })
  it('treats a session that never states the flag as a branch, as the contract default does', () => {
    const { can } = withMe(admin)
    expect(can('subscription.manage')).toBe(false)
    expect(can('branches.manage')).toBe(true)
  })
  it('leaves vendor support the two reads and names it, so a page can say why', () => {
    const { caps, vendorSupport } = withMe({ ...admin, role: 'vendor', is_root_company: true })
    expect(caps.value).toEqual(['subscription.read', 'billing.read'])
    expect(vendorSupport.value).toBe(true)
    expect(withMe({ ...admin, role: 'admin', is_root_company: true }).vendorSupport.value).toBe(false)
  })
  it('still drops the write capabilities for a read-only account', () => {
    const { can } = withMe({ ...admin, read_only: true })
    expect(['tenant.delete', 'subscription.manage', 'branches.manage'].some(can)).toBe(false)
  })
})
