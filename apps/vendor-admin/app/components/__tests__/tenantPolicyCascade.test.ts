import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { failureKey } from '../../composables/useStepUp'
import { showsSharedBackups } from '../../utils/sharedBackups'
import { operationStatusBadge } from '../../utils/vendorBadges'
import type { CatalogVersion } from '../../utils/vendorCatalogVersions'
import { commercialErrorKey, commercialFailure, keyLabel } from '../../utils/vendorCommercial'
import { buildVendorPolicy, catalogFeatureDefinitions, toggleVendorFeature } from '../../utils/vendorPolicy'
import { loadSfc } from './sfc'

const CATALOG: CatalogVersion[] = [{
  id: 'cat-1',
  version: '2026.12',
  status: 'published',
  created_at: '2026-11-01T00:00:00.000Z',
  solution: {
    tiers: [{
      id: 'people',
      name: 'People',
      modules: ['liwan_hr'],
      features: ['boolean:fieldwork.enabled', 'boolean:fieldwork.maps', 'boolean:fieldwork.routes'],
      feature_modules: {
        'fieldwork.maps': { parent: 'fieldwork.enabled' },
        'fieldwork.routes': { parent: 'fieldwork.enabled', requires: ['fieldwork.maps'] },
      },
    }],
  },
}]

function mountPanel(observedPolicy: Record<string, boolean | number | null>) {
  const request = vi.fn(async (_path: string, _options?: Record<string, unknown>) => ({ id: 'op-1' }))
  const tenant = Vue.ref({
    id: 't-hr',
    name: 'Acme',
    commercial_mode: 'saas',
    hosting_model: 'dedicated_managed',
    inventory_target: 'x',
    catalog_version: '2026.12',
    catalog_tier: 'people',
    status: 'active',
    desired_policy: {},
    observed_policy: observedPolicy,
    policy_revision: 4,
    health_checked_at: null,
    operations_enabled: true,
    available_operations: ['tenant.entitle'],
    created_at: '2026-11-01T00:00:00.000Z',
  })
  const sfc = loadSfc('components/vendor/TenantOperationsPanel.vue', {
    useI18n: () => ({ t: (key: string) => key, te: () => false }),
    commercialErrorKey,
    commercialFailure,
    failureKey,
    keyLabel,
    showsSharedBackups,
    formatBusinessDateTime: (value: string) => value,
    operationStatusBadge,
    buildVendorPolicy,
    catalogFeatureDefinitions,
    toggleVendorFeature,
    navigateTo: vi.fn(async () => {}),
    _useModel: () => Vue.ref(false),
    onBeforeUnmount: () => {},
    useVendorApi: () => ({ request }),
    useVendorContext: () => ({ can: () => true }),
    useVendorTenant: () => ({ data: tenant, error: Vue.ref(null), pending: Vue.ref(false), refresh: vi.fn(async () => {}) }),
    useTenantRecentOperations: () => ({ data: Vue.ref([]), error: Vue.ref(null), pending: Vue.ref(false), refresh: vi.fn(async () => {}) }),
    useVendorCatalogVersions: () => ({ load: () => ({ data: Vue.ref(CATALOG) }) }),
  })
  const mounted = sfc.mount({ tenantId: 't-hr' })
  const checkbox = async (key: string) => {
    const { captured } = await mounted.render()
    const node = captured.find(entry => entry.name === 'UCheckbox' && entry.attrs['aria-label'] === key)
    if (!node) throw new Error(`Missing UCheckbox for ${key}`)
    return node
  }
  const checked = async (key: string) => {
    const attrs = (await checkbox(key)).attrs
    return attrs['model-value'] ?? attrs.modelValue
  }
  const tick = async (key: string, enabled: boolean) => {
    const node = await checkbox(key)
    ;(node.attrs['onUpdate:modelValue'] as (value: boolean) => void)(enabled)
    await Vue.nextTick()
  }
  return { ...mounted, request, checked, tick }
}

describe('TenantOperationsPanel feature dependency wiring', () => {
  it('cascades parent and required modules on when fieldwork.routes is ticked and sends them in the entitlement payload', async () => {
    const panel = mountPanel({ 'users.limit': 10, 'fieldwork.enabled': false, 'fieldwork.maps': false, 'fieldwork.routes': false })

    await panel.tick('fieldwork.routes', true)
    expect(await panel.checked('fieldwork.enabled')).toBe(true)
    expect(await panel.checked('fieldwork.maps')).toBe(true)
    expect(await panel.checked('fieldwork.routes')).toBe(true)

    panel.state.reason.value = 'Enable routes for tenant'
    await panel.state.enqueueOperation()

    expect(panel.state.actionError.value).toBeNull()
    expect(panel.request).toHaveBeenCalledTimes(1)
    const [path, options] = panel.request.mock.calls[0]!
    expect(path).toBe('tenants/t-hr/operations')
    expect(options).toEqual({
      method: 'POST',
      body: expect.objectContaining({
        type: 'tenant.entitle',
        expected_revision: 4,
        reason: 'Enable routes for tenant',
        features: expect.objectContaining({
          'fieldwork.enabled': true,
          'fieldwork.maps': true,
          'fieldwork.routes': true,
        }),
      }),
    })
  })

  it('clears fieldwork.routes when fieldwork.maps is cleared and sends both off in the entitlement payload', async () => {
    const panel = mountPanel({ 'users.limit': 10, 'fieldwork.enabled': true, 'fieldwork.maps': true, 'fieldwork.routes': true })

    await panel.tick('fieldwork.maps', false)
    expect(await panel.checked('fieldwork.enabled')).toBe(true)
    expect(await panel.checked('fieldwork.maps')).toBe(false)
    expect(await panel.checked('fieldwork.routes')).toBe(false)

    panel.state.reason.value = 'Disable maps for tenant'
    await panel.state.enqueueOperation()

    expect(panel.state.actionError.value).toBeNull()
    expect(panel.request).toHaveBeenCalledTimes(1)
    const [, options] = panel.request.mock.calls[0]!
    expect(options).toEqual({
      method: 'POST',
      body: expect.objectContaining({
        type: 'tenant.entitle',
        features: expect.objectContaining({
          'fieldwork.enabled': true,
          'fieldwork.maps': false,
          'fieldwork.routes': false,
        }),
      }),
    })
  })
})
