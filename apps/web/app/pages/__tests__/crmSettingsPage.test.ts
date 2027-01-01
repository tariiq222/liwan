import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../settings/apps/crm/index.vue')
const LISTS = ['CrmStageListCard', 'CrmOutcomeListCard', 'CrmNamedListCard']
const READ_ONLY = 'data-testid="crm-tenant-lists-readonly"'
const section = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })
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
  props: { testId: String },
  setup: (props, { attrs, slots }) => () => Vue.h('section', { ...attrs, 'data-testid': props.testId }, slots.default?.()),
})
const NavRow = Vue.defineComponent({
  inheritAttrs: false,
  props: { label: String, to: [String, Object], testId: String, icon: String, tint: String },
  setup: (props) => () => Vue.h('a', { 'data-testid': props.testId, 'data-to': typeof props.to === 'string' ? props.to : JSON.stringify(props.to), 'data-tint': props.tint }, props.label),
})
const marker = (name: string) => Vue.defineComponent({
  inheritAttrs: false,
  props: { canEdit: Boolean },
  setup: (props) => () => Vue.h('div', { 'data-list': name, 'data-can-edit': String(props.canEdit) }),
})
const idle = marker('other')

const PAGE_TARGETS: Record<string, string> = {
  crm: '/settings/apps/crm',
  sales: '/settings/apps/sales',
  customers: '/settings/apps/customers',
  products: '/settings/apps/products',
  subscriptions: '/settings/apps/subscriptions',
}

interface RenderOptions {
  can?: (capability: string) => boolean
  query?: Record<string, string>
  hash?: string
  activeTab?: string
  visiblePages?: string[]
}

function render(settings: { can_manage_tenant_lists: boolean }, options: RenderOptions = {}) {
  const { can = () => true, query = {}, hash = '', activeTab = 'workflow', visiblePages = ['crm', 'sales', 'customers', 'products'] } = options
  const lists = Object.fromEntries(LISTS.map(name => [`@/components/crm/settings/${name}.vue`, { __esModule: true, default: marker(name) }]))
  const others = Object.fromEntries(['CrmCustomFieldsCard', 'CrmDistributionCard', 'CrmFollowupCard', 'CrmIntakesSection', 'CrmPackageListCard', 'CrmPresetCard', 'CrmPricingCard', 'CrmPrivacyCard', 'CrmTermsCard']
    .map(name => [`@/components/crm/settings/${name}.vue`, { __esModule: true, default: idle }]))
  return renderShared(file, {}, {}, {
    stubs: {
      ...DEFAULT_STUBS,
      SharedSettingsPage: section('main'),
      SharedPageHeader: section('header'),
      SharedPageState: PageState,
      SharedForbiddenState: section('div'),
      SharedRouteTabs: RouteTabs,
      SharedSettingsNavList: NavList,
      SharedSettingsNavRow: NavRow,
    },
    globals: {
      useAccess: () => ({ can }),
      useRoute: () => ({ path: '/settings/apps/crm', fullPath: '/settings/apps/crm', query, hash }),
      useSettingsPage: () => ({
        parts: Vue.ref([{ id: 'preset' }, { id: 'terms' }, { id: 'stages' }, { id: 'privacy' }]),
        shows: () => true,
        tabItems: Vue.ref([{ key: 'settings-tab-basics', label: 'basics', to: '/settings/apps/crm', active: activeTab === 'basics' }]),
        activeTab: Vue.ref(activeTab),
      }),
      useSettingsDomain: () => ({
        title: Vue.computed(() => 'Sales & Customers'),
        description: Vue.computed(() => 'Sales & Customers desc'),
        icon: Vue.computed(() => 'i-lucide-briefcase-business'),
        hasPage: (id: string) => visiblePages.includes(id),
        pageTarget: (id: string) => (visiblePages.includes(id) ? PAGE_TARGETS[id] ?? null : null),
        buildTabs: (defs: Array<{ id: string; labelKey: string; to: unknown; visible: boolean; active: boolean }>) => {
          const visible = defs.filter(d => d.visible)
          return visible.length < 2 ? [] : visible.map(d => ({ key: `settings-domain-tab-${d.id}`, label: d.labelKey, to: d.to, active: d.active }))
        },
      }),
    },
    modules: {
      ...lists,
      ...others,
      '@/composables/crm/useCrmSettings': {
        useCrmSettings: () => ({ data: Vue.ref(settings), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: async () => ({ data: settings }) }),
      },
    },
  })
}

describe('the CRM settings page', () => {
  it('shows the read-only notice and read-only lists when only the root company manager may change them', async () => {
    const html = await render({ can_manage_tenant_lists: false })
    expect(html).toContain(READ_ONLY)
    for (const name of LISTS) expect(html).toContain(`data-list="${name}" data-can-edit="false"`)
  })

  it('shows editable lists and no notice when the server allows the lists', async () => {
    const html = await render({ can_manage_tenant_lists: true })
    expect(html).not.toContain(READ_ONLY)
    for (const name of LISTS) expect(html).toContain(`data-list="${name}" data-can-edit="true"`)
  })

  it('shows no notice to a reader, who cannot change anything anyway', async () => {
    const html = await render({ can_manage_tenant_lists: false }, { can: capability => capability === 'crm.settings.read' })
    expect(html).not.toContain(READ_ONLY)
  })

  it('renders domain tabs, pill sub-tabs, and calm nav rows for accessible customers and products pages', async () => {
    const html = await render({ can_manage_tenant_lists: true }, { activeTab: 'basics' })
    expect(html).toContain('data-testid="sales-customers-domain-tabs"')
    expect(html).toContain('data-testid="settings-domain-tab-customers" data-active="true"')
    expect(html).toContain('data-testid="settings-domain-tab-sales" data-active="false" data-to="/settings/apps/sales"')
    expect(html).toContain('data-variant="pill"')
    expect(html).toContain('data-testid="sales-customers-nav-customers" data-to="/settings/apps/customers" data-tint="blue"')
    expect(html).toContain('data-testid="sales-customers-nav-products" data-to="/settings/apps/products" data-tint="amber"')
  })

  it('reveals privacy on the domain settings tab while keeping other panels mounted via v-show and restores anchored CRM parts', async () => {
    const panelTag = (html: string, testId: string) => html.match(new RegExp(`<div[^>]*data-testid="${testId}"[^>]*>`))?.[0] ?? ''

    const onSettings = await render({ can_manage_tenant_lists: true }, { activeTab: 'basics', query: { tab: 'settings' } })
    expect(onSettings).toContain('data-testid="settings-domain-tab-settings" data-active="true"')
    expect(panelTag(onSettings, 'settings-panel-basics')).toContain('style="display:none;"')
    expect(panelTag(onSettings, 'settings-panel-privacy')).not.toContain('display:none')

    const anchored = await render({ can_manage_tenant_lists: true }, { activeTab: 'basics', query: { tab: 'settings' }, hash: '#terms' })
    expect(anchored).toContain('data-testid="settings-domain-tab-customers" data-active="true"')
    expect(panelTag(anchored, 'settings-panel-basics')).not.toContain('display:none')
  })

  it('hides customers and products nav rows when the user has neither page', async () => {
    const html = await render({ can_manage_tenant_lists: true }, { visiblePages: ['crm', 'sales'] })
    expect(html).not.toContain('sales-customers-related-nav')
    expect(html).not.toContain('sales-customers-nav-customers')
    expect(html).not.toContain('sales-customers-nav-products')
  })
})

describe('the page of one lead intake', () => {
  const edit = resolve(import.meta.dirname, '../settings/apps/crm/intakes/[id]/edit.vue')
  const CARDS = ['CrmIntakeForm', 'CrmIntakeKeysCard', 'CrmIntakeSitesCard', 'CrmIntakeSnippetCard']

  function renderIntake(mode: 'server' | 'web_form') {
    return renderShared(edit, {}, {}, {
      stubs: { ...DEFAULT_STUBS, SharedPageContainer: section('main'), SharedPageHeader: section('header'), SharedPageState: PageState, SharedForbiddenState: section('div') },
      globals: {
        useAccess: () => ({ can: () => true }),
        useRoute: () => ({ params: { id: '4' }, query: {} }),
      },
      modules: {
        '@liwan/ui/app/utils/safeReturnTo': { safeReturnTo: (_value: unknown, fallback: string) => fallback },
        '@/utils/routeQuery': { queryPositiveInt: () => 4 },
        '@/composables/crm/useCrmIntakes': {
          useCrmIntake: () => ({ data: Vue.ref({ id: 4, name: 'قناة', mode }), error: Vue.ref(null), isPending: Vue.ref(false), refetch: async () => {} }),
        },
        ...Object.fromEntries(CARDS.map(name => [`@/components/crm/settings/${name}.vue`, { __esModule: true, default: marker(name) }])),
      },
    })
  }

  it('a web form page shows the sites card and no keys card; a server page the reverse', async () => {
    const webForm = await renderIntake('web_form')
    expect(webForm).toContain('data-list="CrmIntakeSitesCard"')
    expect(webForm).toContain('data-list="CrmIntakeSnippetCard"')
    expect(webForm).not.toContain('data-list="CrmIntakeKeysCard"')

    const server = await renderIntake('server')
    expect(server).toContain('data-list="CrmIntakeKeysCard"')
    expect(server).not.toContain('data-list="CrmIntakeSitesCard"')
    expect(server).not.toContain('data-list="CrmIntakeSnippetCard"')
  })
})
