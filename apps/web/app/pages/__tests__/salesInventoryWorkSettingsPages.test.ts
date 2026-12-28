import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'

const pageFile = (relative: string) => resolve(import.meta.dirname, '../settings/apps', relative)

const section = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()),
})
const PageHeader = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: String, description: String, icon: String, backTo: [String, Object], backLabel: String },
  setup: (props) => () => Vue.h('header', {
    'data-title': props.title,
    'data-back-to': typeof props.backTo === 'string' ? props.backTo : props.backTo ? JSON.stringify(props.backTo) : undefined,
    'data-back-label': props.backLabel,
  }),
})
const ListPage = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: String, backTo: [String, Object], backLabel: String },
  setup: (props, { slots }) => () => Vue.h('main', {
    'data-list-page': 'true',
    'data-title': props.title,
    'data-back-to': typeof props.backTo === 'string' ? props.backTo : undefined,
    'data-back-label': props.backLabel,
  }, slots.default?.()),
})
const PageState = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const RouteTabs = Vue.defineComponent({
  inheritAttrs: false,
  props: { items: Array, variant: String },
  setup: (props, { attrs }) => () => Vue.h(
    'nav',
    { ...attrs, 'data-variant': props.variant ?? 'underline' },
    (props.items as Array<{ key: string; active: boolean; to: unknown }> ?? []).map(item =>
      Vue.h('a', { 'data-testid': item.key, 'data-active': String(item.active), 'data-to': typeof item.to === 'string' ? item.to : JSON.stringify(item.to) }),
    ),
  ),
})
const NavList = Vue.defineComponent({
  inheritAttrs: false,
  props: { id: String, title: String, testId: String },
  setup: (props, { attrs, slots }) => () => Vue.h('section', { ...attrs, id: props.id, 'data-nav-list': 'true', 'data-testid': props.testId }, slots.default?.()),
})
const NavRow = Vue.defineComponent({
  inheritAttrs: false,
  props: { label: String, to: [String, Object], testId: String, icon: String, tint: String },
  setup: (props) => () => Vue.h('a', {
    'data-nav-row': 'true',
    'data-testid': props.testId,
    'data-to': typeof props.to === 'string' ? props.to : JSON.stringify(props.to),
    'data-tint': props.tint,
  }, props.label),
})
const card = (name: string) => Vue.defineComponent({ inheritAttrs: false, setup: () => () => Vue.h('div', { 'data-card': name }) })
const panelTag = (html: string, testId: string) => html.match(new RegExp(`<div[^>]*data-testid="${testId}"[^>]*>`))?.[0] ?? ''

const baseStubs = {
  ...DEFAULT_STUBS,
  SharedSettingsPage: section('main'),
  SharedPageHeader: PageHeader,
  SharedListPage: ListPage,
  SharedPageState: PageState,
  SharedForbiddenState: section('div'),
  SharedRouteTabs: RouteTabs,
  SharedSettingsNavList: NavList,
  SharedSettingsNavRow: NavRow,
  NuxtPage: card('NuxtPage'),
}

const TARGETS: Record<string, string> = {
  crm: '/settings/apps/crm',
  sales: '/settings/apps/sales',
  customers: '/settings/apps/customers',
  products: '/settings/apps/products',
  subscriptions: '/settings/apps/subscriptions',
  inventory: '/settings/apps/inventory',
  purchase: '/settings/apps/purchase',
  projects: '/settings/apps/projects',
  operations: '/settings/apps/operations/processes',
  meetings: '/settings/apps/meetings',
}

function makeDomain(title: string, visiblePages: string[]) {
  return () => ({
    title: Vue.computed(() => title),
    description: Vue.computed(() => `${title} description`),
    icon: Vue.computed(() => 'i-lucide-settings'),
    hasPage: (id: string) => visiblePages.includes(id),
    pageTarget: (id: string) => (visiblePages.includes(id) ? TARGETS[id] ?? null : null),
    buildTabs: (defs: Array<{ id: string; labelKey: string; to: unknown; visible: boolean; active: boolean }>) => {
      const visible = defs.filter(d => d.visible)
      return visible.length < 2 ? [] : visible.map(d => ({ key: `settings-domain-tab-${d.id}`, label: d.labelKey, to: d.to, active: d.active }))
    },
  })
}

describe('Domain #9 (sales-customers) settings pages', () => {
  const salesModules = {
    '@/components/sales/settings/SalesPresetsCard.vue': { __esModule: true, default: card('SalesPresetsCard') },
    '@/components/sales/settings/SalesVisibilityCard.vue': { __esModule: true, default: card('SalesVisibilityCard') },
    '@/components/sales/settings/SalesQuotationsCard.vue': { __esModule: true, default: card('SalesQuotationsCard') },
    '@/components/sales/settings/SalesInvoicingCard.vue': { __esModule: true, default: card('SalesInvoicingCard') },
    '@/components/sales/settings/SalesOpportunityCard.vue': { __esModule: true, default: card('SalesOpportunityCard') },
    '@/components/sales/settings/SalesDeliveryCard.vue': { __esModule: true, default: card('SalesDeliveryCard') },
    '@/components/sales/settings/SalesPaymentCard.vue': { __esModule: true, default: card('SalesPaymentCard') },
    '@/composables/sales/useSalesSettings': {
      useSalesSettings: () => ({
        data: Vue.ref({ can_manage: true, invoice_down_payment: 'allow', opportunity_win: 'manual', delivery_mode: 'none', payment_to_confirm: 'off' }),
        error: Vue.ref(null),
        isLoading: Vue.ref(false),
        refetch: async () => ({ data: {} }),
      }),
    },
    '@/composables/sales/useSalesPresets': {
      useSalesPresets: () => ({ data: Vue.ref({ items: [{ key: 'services' }] }), refetch: async () => ({}) }),
    },
  }

  it('links Sales to CRM domain tabs, Subscriptions, and Quotation templates when CRM is enabled', async () => {
    const html = await renderShared(pageFile('sales/index.vue'), {}, {}, {
      stubs: baseStubs,
      globals: {
        useRoute: () => ({ path: '/settings/apps/sales', query: {}, hash: '' }),
        useSettingsPage: () => ({ parts: Vue.ref([{ id: 'quotations' }]), shows: () => true }),
        useSettingsDomain: makeDomain('Sales & Customers', ['crm', 'sales', 'subscriptions']),
      },
      modules: salesModules,
    })
    expect(html).toContain('data-testid="settings-domain-tab-customers" data-active="false" data-to="/settings/apps/crm"')
    expect(html).toContain('data-testid="settings-domain-tab-sales" data-active="true" data-to="/settings/apps/sales"')
    expect(html).toContain('data-testid="settings-domain-tab-settings" data-active="false" data-to="{&quot;path&quot;:&quot;/settings/apps/crm&quot;,&quot;query&quot;:{&quot;tab&quot;:&quot;settings&quot;}}"')
    expect(html).toContain('data-testid="sales-domain-nav-subscriptions" data-to="/settings/apps/subscriptions" data-tint="sky"')
    expect(html).toContain('data-testid="sales-domain-nav-templates" data-to="/settings/apps/sales/templates" data-tint="blue"')
    expect(panelTag(html, 'sales-panel-settings')).not.toContain('display:none')
  })

  it('keeps the settings tab local to Sales when CRM is absent and preserves drafts with v-show', async () => {
    const html = await renderShared(pageFile('sales/index.vue'), {}, {}, {
      stubs: baseStubs,
      globals: {
        useRoute: () => ({ path: '/settings/apps/sales', query: { tab: 'settings' }, hash: '' }),
        useSettingsPage: () => ({ parts: Vue.ref([{ id: 'presets' }, { id: 'quotations' }]), shows: () => true }),
        useSettingsDomain: makeDomain('Sales', ['sales', 'subscriptions']),
      },
      modules: salesModules,
    })
    expect(html).toContain('data-testid="settings-domain-tab-settings" data-active="true" data-to="{&quot;path&quot;:&quot;/settings/apps/sales&quot;,&quot;query&quot;:{&quot;tab&quot;:&quot;settings&quot;}}"')
    expect(panelTag(html, 'sales-panel-settings')).not.toContain('display:none')
    expect(panelTag(html, 'sales-panel-main')).toContain('style="display:none;"')
  })

  it('gives Customers and Products a back target to CRM, and gives Subscriptions domain tabs when Sales is absent', async () => {
    const customersHtml = await renderShared(pageFile('customers/index.vue'), {}, {}, {
      stubs: baseStubs,
      globals: {
        useSettingsPage: () => ({ parts: Vue.ref([{ id: 'sharing' }]), shows: () => true }),
        useSettingsDomain: makeDomain('Sales & Customers', ['crm', 'customers']),
      },
      modules: {
        '@/components/customers/settings/CustomerAutoLinkCard.vue': { __esModule: true, default: card('CustomerAutoLinkCard') },
        '@/components/customers/settings/CustomerFieldsCard.vue': { __esModule: true, default: card('CustomerFieldsCard') },
        '@/components/customers/settings/CustomerPartyKindsCard.vue': { __esModule: true, default: card('CustomerPartyKindsCard') },
        '@/components/customers/settings/CustomerPhoneCountryCard.vue': { __esModule: true, default: card('CustomerPhoneCountryCard') },
        '@/components/customers/settings/CustomerSharingCard.vue': { __esModule: true, default: card('CustomerSharingCard') },
        '@/composables/customers/useCustomerSettings': {
          useCustomerSettings: () => ({ data: Vue.ref({ can_manage: true }), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: async () => ({}) }),
        },
      },
    })
    expect(customersHtml).toContain('data-back-to="/settings/apps/crm"')
    expect(customersHtml).toContain('data-back-label="Sales &amp; Customers"')

    const subsWithoutSales = await renderShared(pageFile('subscriptions/index.vue'), {}, {}, {
      stubs: baseStubs,
      globals: {
        useSettingsPage: () => ({ parts: Vue.ref([{ id: 'notices' }]), shows: () => true }),
        useSettingsDomain: makeDomain('Sales & Customers', ['crm', 'subscriptions']),
      },
      modules: {
        '@/components/subscriptions/settings/SubscriptionsDefaultsCard.vue': { __esModule: true, default: card('SubscriptionsDefaultsCard') },
        '@/components/subscriptions/settings/SubscriptionsLifecycleCard.vue': { __esModule: true, default: card('SubscriptionsLifecycleCard') },
        '@/components/subscriptions/settings/SubscriptionsNoticesCard.vue': { __esModule: true, default: card('SubscriptionsNoticesCard') },
        '@/composables/subscriptions/useSubscriptionsSettings': {
          useSubscriptionsSettings: () => ({ data: Vue.ref({ can_manage: true }), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: async () => ({}) }),
        },
      },
    })
    expect(subsWithoutSales).toContain('data-testid="sales-customers-domain-tabs"')
    expect(subsWithoutSales).toContain('data-testid="settings-domain-tab-sales" data-active="true" data-to="/settings/apps/subscriptions"')
    expect(subsWithoutSales).toContain('data-testid="settings-domain-tab-customers" data-active="false" data-to="/settings/apps/crm"')
  })
})

describe('Domain #12 (inventory-purchase) settings pages', () => {
  it('splits Inventory into Inventory and Settings tabs with v-show draft preservation and hash override', async () => {
    let readEnabled: boolean | undefined
    const renderInventory = (query: Record<string, string>, hash = '', showsIds = ['negative-stock', 'presets', 'valuation']) => renderShared(pageFile('inventory/index.vue'), {}, {}, {
      stubs: {
        ...baseStubs,
        InventoryNegativeStockCard: card('InventoryNegativeStockCard'),
        InventoryPresetsCard: card('InventoryPresetsCard'),
        InventoryValuationCard: card('InventoryValuationCard'),
      },
      globals: {
        useAccess: () => ({ can: () => true }),
        useRoute: () => ({ path: '/settings/apps/inventory', query, hash }),
        useSettingsPage: () => ({ parts: Vue.ref(showsIds.map(id => ({ id }))), shows: (id: string) => showsIds.includes(id) }),
        useSettingsDomain: makeDomain('Inventory & Purchase', ['inventory', 'purchase']),
      },
      modules: {
        '@/composables/inventory/useInventorySettings': {
          useInventorySettings: (enabled?: Vue.MaybeRefOrGetter<boolean>) => { readEnabled = enabled === undefined ? undefined : Vue.toValue(enabled); return { data: Vue.ref({ can_manage: true, can_manage_valuation: true, valuation: 'periodic' }), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: async () => ({}) } },
          useInventoryPresets: () => ({ data: Vue.ref({ items: [{ key: 'trading' }] }), refetch: async () => ({}) }),
        },
        '@/composables/inventory/useInventoryValuation': {
          useInventoryValuationState: () => ({ data: Vue.ref(null) }),
        },
      },
    })

    const onMain = await renderInventory({})
    expect(readEnabled).toBe(true)
    expect(onMain).toContain('data-testid="settings-domain-tab-inventory" data-active="true"')
    expect(onMain).toContain('data-testid="settings-domain-tab-purchase" data-active="false" data-to="/settings/apps/purchase"')
    expect(panelTag(onMain, 'inventory-panel-main')).not.toContain('display:none')
    expect(panelTag(onMain, 'inventory-panel-settings')).toContain('style="display:none;"')

    const onValuationHash = await renderInventory({}, '#valuation')
    expect(onValuationHash).toContain('data-testid="settings-domain-tab-settings" data-active="true"')
    expect(panelTag(onValuationHash, 'inventory-panel-main')).toContain('style="display:none;"')
    expect(panelTag(onValuationHash, 'inventory-panel-settings')).not.toContain('display:none')

    const reader = await renderInventory({}, '', ['negative-stock'])
    expect(reader).not.toContain('settings-domain-tab-settings')
    await renderInventory({}, '', [])
    expect(readEnabled).toBe(false)
  })

  it('splits Purchase presets onto the Settings tab only when presets exist and keeps approval/receipt mounted', async () => {
    let readEnabled: boolean | undefined
    const renderPurchase = (presetItems: unknown[], query: Record<string, string> = {}, allowed = true) => renderShared(pageFile('purchase/index.vue'), {}, {}, {
      stubs: baseStubs,
      globals: {
        useRoute: () => ({ path: '/settings/apps/purchase', query, hash: '' }),
        useSettingsPage: () => ({ parts: Vue.ref(allowed ? [{ id: 'approval' }, { id: 'receipt' }] : []), shows: () => allowed }),
        useSettingsDomain: makeDomain('Inventory & Purchase', ['inventory', 'purchase']),
      },
      modules: {
        '@/components/purchase/settings/PurchaseApprovalCard.vue': { __esModule: true, default: card('PurchaseApprovalCard') },
        '@/components/purchase/settings/PurchasePresetsCard.vue': { __esModule: true, default: card('PurchasePresetsCard') },
        '@/components/purchase/settings/PurchaseReceiptCard.vue': { __esModule: true, default: card('PurchaseReceiptCard') },
        '@/composables/purchase/usePurchaseSettings': {
          usePurchaseSettings: (enabled?: Vue.MaybeRefOrGetter<boolean>) => { readEnabled = enabled === undefined ? undefined : Vue.toValue(enabled); return { data: Vue.ref({ can_manage: true }), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: async () => ({}) } },
          usePurchasePresets: () => ({ data: Vue.ref({ items: presetItems }), refetch: async () => ({}) }),
        },
      },
    })

    const noPresets = await renderPurchase([])
    expect(readEnabled).toBe(true)
    expect(noPresets).toContain('data-testid="settings-domain-tab-inventory" data-active="false"')
    expect(noPresets).toContain('data-testid="settings-domain-tab-purchase" data-active="true"')
    expect(noPresets).not.toContain('settings-domain-tab-settings')

    const onSettings = await renderPurchase([{ key: 'trading' }], { tab: 'settings' })
    expect(onSettings).toContain('data-testid="settings-domain-tab-settings" data-active="true"')
    expect(panelTag(onSettings, 'purchase-panel-main')).toContain('style="display:none;"')
    expect(panelTag(onSettings, 'purchase-panel-settings')).not.toContain('display:none')
    await renderPurchase([], {}, false)
    expect(readEnabled).toBe(false)
  })
})

describe('Domain #13 (work-projects) settings pages', () => {
  it('renders Projects with domain tabs, pill sub-tabs, and SharedSettingsNavList catalogs preserving test IDs', async () => {
    const html = await renderShared(pageFile('projects.vue'), {}, {}, {
      stubs: baseStubs,
      globals: {
        useAccess: () => ({ can: () => true }),
        useRoute: () => ({ path: '/settings/apps/projects', fullPath: '/settings/apps/projects?tab=reminders', query: { tab: 'reminders' }, hash: '' }),
        useSettingsPage: () => ({
          parts: Vue.ref([{ id: 'project-creation' }, { id: 'catalogs' }]),
          groups: Vue.ref([{ id: 'basics', parts: ['project-creation'] }, { id: 'reminders', parts: ['catalogs'] }]),
          shows: () => true,
          tabItems: Vue.ref([{ key: 'settings-tab-basics', label: 'basics', to: '/settings/apps/projects', active: false }, { key: 'settings-tab-reminders', label: 'reminders', to: '/settings/apps/projects?tab=reminders', active: true }]),
          activeTab: Vue.ref('reminders'),
          inTab: (id: string) => id === 'catalogs',
        }),
        useSettingsDomain: makeDomain('Work & Projects', ['projects', 'operations', 'meetings']),
      },
      modules: {
        '@/components/settings/ProjectSettingsForm.vue': { __esModule: true, default: card('ProjectSettingsForm') },
        '@/composables/useProjectSettings': {
          useProjectSettings: () => ({ data: Vue.ref({}), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: async () => ({}) }),
        },
        '@liwan/ui/app/utils/safeReturnTo': { returnToQuery },
      },
    })
    expect(html).toContain('data-testid="settings-domain-tab-operations" data-active="false" data-to="/settings/apps/operations/processes"')
    expect(html).toContain('data-testid="settings-domain-tab-settings" data-active="true"')
    expect(html).toContain('data-variant="pill"')
    expect(html).toContain('id="catalogs" data-nav-list="true"')
    expect(html).toContain('data-testid="catalog-types-link"')
    expect(html).toContain('data-testid="catalog-units-link"')
    expect(html).toContain('/settings/apps/projects/catalogs/types')
  })

  it('links Meetings and Operations processes bidirectionally via SharedSettingsNavRow under Work & Projects', async () => {
    const meetingsHtml = await renderShared(pageFile('meetings/index.vue'), {}, {}, {
      stubs: baseStubs,
      globals: {
        useAccess: () => ({ can: () => true }),
        useSettingsPage: () => ({ parts: Vue.ref([{ id: 'schedule' }]), shows: () => true }),
        useSettingsDomain: makeDomain('Work & Projects', ['projects', 'operations', 'meetings']),
      },
      modules: {
        '@/components/meetings/MeetingScheduleCard.vue': { __esModule: true, default: card('MeetingScheduleCard') },
        '@/composables/useMeetingSettings': {
          useMeetingSettings: () => ({ data: Vue.ref({}), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: async () => ({}) }),
        },
      },
    })
    expect(meetingsHtml).toContain('data-testid="settings-domain-tab-operations" data-active="true" data-to="/settings/apps/meetings"')
    expect(meetingsHtml).toContain('data-testid="work-projects-nav-operations" data-to="/settings/apps/operations/processes"')

    const opsHtml = await renderShared(pageFile('operations/processes/index.vue'), {}, {}, {
      stubs: baseStubs,
      globals: {
        useSettingsPage: () => ({ parts: Vue.ref([{ id: 'processes' }]), shows: () => true }),
        useSettingsDomain: makeDomain('Work & Projects', ['projects', 'operations', 'meetings']),
      },
      modules: {
        '@/components/operations/ProcessList.vue': { __esModule: true, default: card('ProcessList') },
        '@/composables/operations/listPage': {
          useProcessListPage: () => Vue.reactive({ title: 'Processes', createTo: '/settings/apps/operations/processes/new', createLabel: 'New process' }),
        },
      },
    })
    expect(opsHtml).toContain('data-list-page="true"')
    expect(opsHtml).toContain('data-back-to="/settings/apps/projects"')
    expect(opsHtml).toContain('id="processes"')
    expect(opsHtml).toContain('data-testid="settings-domain-tab-operations" data-active="true" data-to="/settings/apps/operations/processes"')
    expect(opsHtml).toContain('data-testid="work-projects-nav-meetings" data-to="/settings/apps/meetings"')
  })
})
