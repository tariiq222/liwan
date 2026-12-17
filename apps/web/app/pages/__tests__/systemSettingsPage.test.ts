import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../settings/system.vue')
const section = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, [slots.actions?.(), slots.default?.()]) })
// The real PageState routes loading, a failed request and the content; this stand-in keeps those three outcomes visible.
const SharedPageState = Vue.defineComponent({
  inheritAttrs: false,
  props: { loading: Boolean, error: { type: null, default: null } },
  emits: ['retry'],
  setup: (props, { emit, slots }) => () => props.loading
    ? Vue.h('i', 'LOADING')
    : props.error
      ? Vue.h('button', { 'data-testid': 'retry', onClick: () => emit('retry') }, 'ERROR')
      : slots.default?.(),
})
const messages = {
  'settings.storage.companyScope': 'COMPANY SCOPE', 'settings.tenantExport.summaryEmpty': 'NO EXPORT YET',
  'settings.storage.summaryUsedUnlimited': 'USED {used}', 'settings.storage.summaryNoFiles': 'NO FILES', 'settings.storage.bytes': '{value} B',
  'settings.tenantExport.states.done': 'DONE', 'settings.tenantExport.latestAt': 'LATEST {date}',
}
const query = (patch: Record<string, unknown> = {}) => ({
  data: Vue.ref(null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn(), ...patch,
})

function render({ storage = query(), list = query() } = {}) {
  return renderShared(file, {}, {}, {
    messages,
    stubs: { ...DEFAULT_STUBS, SharedPageState, SharedSettingsPage: section('main'), SharedRecordSection: section('section'), SharedPageHeader: section('header'), SharedForbiddenState: section('div'), SharedProgress: section('div'), SharedStatusBadge: section('b'), NuxtPage: section('div') },
    globals: {
      useRoute: () => ({ path: '/settings/system' }),
      useSettingsPage: () => ({ parts: Vue.ref([{ id: 'storage' }, { id: 'export' }]), shows: () => true }),
      useAccess: () => ({ can: () => false }),
      useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1 }, tz: 'Asia/Riyadh' }) }),
      useApi: () => ({ $api: vi.fn() }),
    },
    modules: {
      '@tanstack/vue-query': { useQuery: () => storage },
      '@liwan/contracts': { StorageInventorySchema: {} },
      '@liwan/ui/app/utils/formatDate': { formatDateTime: (value: string) => value },
      '@/components/settings/MaintenanceSettings.vue': { __esModule: true, default: section('div') },
      '@/composables/useMaintenance': { useMaintenance: () => query(), useMaintenanceActions: () => ({ preference: {}, update: {} }) },
      '@/composables/useTenantExport': { useTenantExport: () => ({ list }) },
      '@/utils/tenantExport': { exportStateTone: () => 'neutral', isBranchIdentity: () => false },
    },
  })
}

describe('settings system page summaries', () => {
  it('shows an error state with retry in both cards, never the empty export note, when the requests fail', async () => {
    const html = await render({ storage: query({ error: Vue.ref(new Error('down')) }), list: query({ error: Vue.ref(new Error('down')) }) })
    expect(html.match(/data-testid="retry"/g)).toHaveLength(2)
    expect(html).not.toContain('NO EXPORT YET')
    expect(html).not.toContain('COMPANY SCOPE')
  })

  it('shows the empty export note and the company scope note only after both requests succeeded', async () => {
    const html = await render()
    expect(html).toContain('NO EXPORT YET')
    expect(html).toContain('COMPANY SCOPE')
    expect(html).not.toContain('data-testid="retry"')
  })

  it('shows the latest export when one exists', async () => {
    const html = await render({ list: query({ data: Vue.ref({ items: [{ state: 'done', requested_at: '2030-01-01', finished_at: null }] }) }) })
    expect(html).toContain('data-testid="system-export-summary"')
    expect(html).not.toContain('NO EXPORT YET')
  })
})
