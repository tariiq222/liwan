import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { loadSfc } from './sfc'

async function workspace(status: string) {
  const tenant = { id: 'tenant-9', status }
  const useVendorTenant = vi.fn((_id: Vue.Ref<string>) => ({ data: Vue.ref(tenant), error: Vue.ref(null), pending: Vue.ref(false), refresh: vi.fn() }))
  const useWorkspaceProvisioning = vi.fn((_id: Vue.Ref<string>, _polling: () => boolean) => ({ provisioning: null }))
  const component = loadSfc('components/vendor/UnownedWorkspace.vue', { useVendorTenant, useWorkspaceProvisioning }).mount({ tenantId: 'tenant-9' })
  const find = async (name: string) => (await component.render()).captured.find(node => node.name === name)!.attrs
  return { component, tenant, find, useVendorTenant, useWorkspaceProvisioning }
}

describe('the panels of a workspace without a customer', () => {
  it('mounts the workspace and operations panels of that workspace and polls its setup once', async () => {
    const { tenant, find, useVendorTenant, useWorkspaceProvisioning } = await workspace('active')
    expect(useVendorTenant.mock.calls[0]![0].value).toBe('tenant-9')
    expect((await find('VendorTenantProperties')).tenant).toEqual(tenant)
    expect((await find('VendorWorkspacePanel')).tenant).toEqual(tenant)
    expect((await find('VendorTenantOperationsPanel'))['tenant-id']).toBe('tenant-9')
    expect(useWorkspaceProvisioning).toHaveBeenCalledOnce()
    expect(useWorkspaceProvisioning.mock.calls[0]![1]()).toBe(true)
  })
  it('does not poll a deleted workspace', async () => {
    const { useWorkspaceProvisioning } = await workspace('deleted')
    expect(useWorkspaceProvisioning.mock.calls[0]![1]()).toBe(false)
  })
  it('guards unsent input of the operations panel, except across the list filters that keep it mounted', async () => {
    const { find } = await workspace('active')
    expect((await find('SharedUnsavedChanges')).dirty).toBe(false)
    const update = (await find('VendorTenantOperationsPanel'))['onUpdate:dirty'] as (value: boolean) => void
    update(true)
    const guard = await find('SharedUnsavedChanges')
    expect(guard.dirty).toBe(true)
    expect(guard['ignore-query-keys']).toEqual(['status', 'page'])
  })
})
