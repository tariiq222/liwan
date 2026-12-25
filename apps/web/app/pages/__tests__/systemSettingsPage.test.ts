import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { canReach, type AccessIdentity } from '../../utils/accessPolicy'
import { visibleSettingsPages } from '../../composables/nav/shellModules'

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
const SharedRouteTabs = Vue.defineComponent({
  inheritAttrs: false,
  props: ['items', 'ariaLabel'],
  setup: props => () => Vue.h(
    'nav',
    { 'data-testid': 'route-tabs', 'aria-label': props.ariaLabel },
    (props.items as Array<{ key: string; label: string; active: boolean }>).map(item =>
      Vue.h('a', { 'data-testid': item.key, 'data-active': String(item.active) }, item.label),
    ),
  ),
})
const SharedSettingsNavList = Vue.defineComponent({
  inheritAttrs: false,
  props: ['id', 'title', 'description', 'testId'],
  setup: (props, { slots }) => () => Vue.h('section', { id: props.id, 'data-testid': props.testId, 'data-title': props.title }, slots.default?.()),
})
const SharedSettingsNavRow = Vue.defineComponent({
  inheritAttrs: false,
  props: ['label', 'summary', 'icon', 'tint', 'to', 'testId'],
  setup: props => () => Vue.h('a', {
    'data-testid': props.testId,
    'data-to': typeof props.to === 'string' ? props.to : JSON.stringify(props.to),
    'data-icon': props.icon,
    'data-tint': props.tint,
  }, props.label),
})
const messages = {
  'settings.storage.companyScope': 'COMPANY SCOPE', 'settings.tenantExport.summaryEmpty': 'NO EXPORT YET',
  'settings.storage.summaryUsedUnlimited': 'USED {used}', 'settings.storage.summaryNoFiles': 'NO FILES', 'settings.storage.bytes': '{value} B',
  'settings.tenantExport.states.done': 'DONE', 'settings.tenantExport.latestAt': 'LATEST {date}',
}
const query = (patch: Record<string, unknown> = {}) => ({
  data: Vue.ref(null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn(), ...patch,
})

function render({
  storage = query(),
  list = query(),
  maintenance = query(),
  visibleParts = ['storage', 'export', 'maintenance', 'audit'],
  identity = { id: 1, company: { id: 1 }, tz: 'Asia/Riyadh', capabilities: [] } as AccessIdentity & { id: number; company: { id: number }; tz: string },
  path = '/settings/system',
  routeQuery = {} as Record<string, string>,
  hash = '',
} = {}) {
  const buildTabs = (defs: Array<{ id: string; labelKey: string; to: unknown; visible: boolean; active: boolean }>) => {
    const visible = defs.filter(def => def.visible)
    if (visible.length < 2) return []
    return visible.map(def => ({ key: `settings-domain-tab-${def.id}`, label: def.labelKey, to: def.to, active: def.active }))
  }
  return renderShared(file, {}, {}, {
    messages,
    stubs: {
      ...DEFAULT_STUBS,
      SharedPageState,
      SharedRouteTabs,
      SharedSettingsNavList,
      SharedSettingsNavRow,
      SharedSettingsPage: section('main'),
      SharedRecordSection: section('section'),
      SharedPageHeader: Vue.defineComponent({
        inheritAttrs: false,
        props: ['title', 'description', 'icon'],
        setup: props => () => Vue.h('header', { 'data-testid': 'page-header', 'data-title': props.title, 'data-description': props.description, 'data-icon': props.icon }),
      }),
      SharedForbiddenState: Vue.defineComponent({ setup: () => () => Vue.h('div', { 'data-testid': 'forbidden' }) }),
      SharedProgress: section('div'),
      SharedStatusBadge: section('b'),
      NuxtPage: Vue.defineComponent({ setup: () => () => Vue.h('div', { 'data-testid': 'nuxt-page' }) }),
    },
    globals: {
      useRoute: () => ({ path, query: routeQuery, hash }),
      useHydrated: () => Vue.ref(true),
      useSettingsPage: () => ({
        parts: Vue.ref(visibleParts.map(id => ({ id }))),
        shows: (id: string) => visibleParts.includes(id),
      }),
      useSettingsDomain: () => ({
        title: Vue.computed(() => 'settings.domains.system.title'),
        description: Vue.computed(() => 'settings.domains.system.description'),
        icon: Vue.computed(() => 'i-lucide-server'),
        buildTabs,
      }),
      useAccess: () => ({ can: (cap: string) => canReach(identity, cap) }),
      useMe: () => ({ me: Vue.ref(identity) }),
      useApi: () => ({ $api: vi.fn() }),
    },
    modules: {
      '@tanstack/vue-query': { useQuery: () => storage },
      '@liwan/contracts': { StorageInventorySchema: {} },
      '@liwan/ui/app/utils/formatDate': { formatDateTime: (value: string) => value },
      '@/components/settings/MaintenanceSettings.vue': { __esModule: true, default: Vue.defineComponent({ setup: () => () => Vue.h('div', { 'data-testid': 'maintenance-settings' }) }) },
      '@/composables/useMaintenance': { useMaintenance: () => maintenance, useMaintenanceActions: () => ({ preference: {}, update: {} }) },
      '@/composables/useTenantExport': { useTenantExport: () => ({ list }) },
      '@/utils/accessPolicy': { canReach },
      '@/utils/tenantExport': { exportStateTone: () => 'neutral', isBranchIdentity: () => false },
    },
  })
}

describe('settings system page summaries and tabs', () => {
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

  it('shows the 3 tabs ending with Settings and capability-gates each unified audit row', async () => {
    const fullIdentity = {
      id: 1, company: { id: 1 }, tz: 'Asia/Riyadh',
      capabilities: ['access.audit.read', 'finance.audit.read', 'hr.payroll.audit.read'],
      platform: {
        readable_features: ['finance.enabled', 'hr.enabled', 'hr.payroll'],
        writable_features: ['finance.enabled', 'hr.enabled', 'hr.payroll'],
      },
    }
    const html = await render({ identity: fullIdentity, routeQuery: { tab: 'audit' } })
    const tabOrder = ['settings-domain-tab-storage', 'settings-domain-tab-audit', 'settings-domain-tab-settings'].map(id => html.indexOf(id))
    expect(tabOrder.every(i => i >= 0)).toBe(true)
    expect(tabOrder).toEqual([...tabOrder].sort((a, b) => a - b))
    expect(html).toContain('data-testid="settings-domain-tab-audit" data-active="true"')
    expect(html).toContain('data-testid="system-audit-access-log" data-to="/settings/team/access-log"')
    expect(html).toContain('data-testid="system-audit-finance" data-to="/settings/apps/finance/audit"')
    expect(html).toContain('data-testid="system-audit-hr" data-to="/settings/apps/hr/audit"')

    // Without finance.enabled / hr.payroll, only the access audit row appears.
    const accessOnlyHtml = await render({
      identity: {
        id: 1, company: { id: 1 }, tz: 'Asia/Riyadh',
        capabilities: ['access.audit.read', 'finance.audit.read', 'hr.payroll.audit.read'],
        platform: { readable_features: ['hr.enabled'], writable_features: ['hr.enabled'] },
      },
    })
    expect(accessOnlyHtml).toContain('data-testid="system-audit-access-log"')
    expect(accessOnlyHtml).not.toContain('data-testid="system-audit-finance"')
    expect(accessOnlyHtml).not.toContain('data-testid="system-audit-hr"')

    // Without any audit capability, the audit tab disappears completely.
    const noAuditHtml = await render()
    expect(noAuditHtml).not.toContain('data-testid="settings-domain-tab-audit"')
    expect(noAuditHtml).toContain('data-testid="settings-domain-tab-storage"')
    expect(noAuditHtml).toContain('data-testid="settings-domain-tab-settings"')
  })

  it('activates the Settings tab on #maintenance and Storage tab on #storage/#export, keeping sub-pages separate', async () => {
    const maintenanceHtml = await render({ hash: '#maintenance', maintenance: query({ data: Vue.ref({ preference: null, releases: { items: [] }, bookings: { items: [] } }) }) })
    expect(maintenanceHtml).toContain('data-testid="settings-domain-tab-settings" data-active="true"')
    expect(maintenanceHtml).toContain('data-testid="maintenance-settings"')

    const exportHashHtml = await render({ hash: '#export', routeQuery: { tab: 'settings' } })
    expect(exportHashHtml).toContain('data-testid="settings-domain-tab-storage" data-active="true"')

    const subPageHtml = await render({ path: '/settings/system/storage' })
    expect(subPageHtml).toContain('data-testid="nuxt-page"')
    expect(subPageHtml).not.toContain('data-testid="page-header"')
  })

  it('lands audit-only roles directly on the audit tab with real visibleSettingsPages parts', async () => {
    const accessAuditIdentity = { id: 1, company: { id: 1 }, tz: 'Asia/Riyadh', capabilities: ['access.audit.read'] }
    const accessParts = visibleSettingsPages(accessAuditIdentity).find(({ page }) => page.id === 'system')?.parts.map(part => part.id) ?? []
    expect(accessParts).toEqual(['audit'])
    const accessHtml = await render({ identity: accessAuditIdentity, visibleParts: accessParts })
    expect(accessHtml).not.toContain('data-testid="forbidden"')
    expect(accessHtml).not.toContain('data-testid="route-tabs"')
    expect(accessHtml).not.toContain('data-testid="system-tab-storage"')
    expect(accessHtml).not.toContain('data-testid="system-tab-settings"')
    expect(accessHtml).toContain('data-testid="system-tab-audit"')
    expect(accessHtml).toContain('data-testid="system-audit-access-log"')
    expect(accessHtml).not.toContain('data-testid="system-audit-finance"')
    expect(accessHtml).not.toContain('data-testid="system-audit-hr"')

    const financeAuditIdentity = {
      id: 1, company: { id: 1 }, tz: 'Asia/Riyadh',
      capabilities: ['finance.audit.read'],
      platform: { readable_features: ['finance.enabled'], writable_features: ['finance.enabled'] },
    }
    const financeParts = visibleSettingsPages(financeAuditIdentity).find(({ page }) => page.id === 'system')?.parts.map(part => part.id) ?? []
    expect(financeParts).toEqual(['audit'])
    const financeHtml = await render({ identity: financeAuditIdentity, visibleParts: financeParts })
    expect(financeHtml).not.toContain('data-testid="forbidden"')
    expect(financeHtml).toContain('data-testid="system-tab-audit"')
    expect(financeHtml).toContain('data-testid="system-audit-finance"')
    expect(financeHtml).not.toContain('data-testid="system-audit-access-log"')

    const noAccessHtml = await render({ identity: { id: 1, company: { id: 1 }, tz: 'Asia/Riyadh', capabilities: [] }, visibleParts: [] })
    expect(noAccessHtml).toContain('data-testid="forbidden"')
  })
})
