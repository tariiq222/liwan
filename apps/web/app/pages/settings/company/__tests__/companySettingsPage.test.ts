import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { settingsActiveGroup, visibleSettingsGroups } from '../../../../composables/nav/settingsSections'

const file = resolve(import.meta.dirname, '../index.vue')
const passthrough = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })

const TAX = { registered: true, price_mode: 'included', choice: 'included', locked: false, can_change: true, is_root_session: true }
const COMPANY_GROUPS = [
  { id: 'identity', labelKey: 'settings.domains.company.tabs.identity', parts: ['profile', 'address', 'contact'] },
  { id: 'settings', labelKey: 'settings.domains.company.tabs.settings', parts: ['tax', 'branding'] },
]

function renderPage(options: {
  visibleParts: string[]
  profile?: { id?: number; name?: string; logo_url?: string | null; vat: string | null } | null
  profileError?: unknown
  taxData?: typeof TAX | null
  brandingData?: { primary_color: string } | null
  tab?: string
  hash?: string
}) {
  const groups = visibleSettingsGroups(COMPANY_GROUPS, options.visibleParts)
  const activeTab = settingsActiveGroup(groups, options.hash ?? '', options.tab)
  const tabItems = groups.length < 2
    ? []
    : groups.map(group => ({
        key: `settings-tab-${group.id}`,
        label: group.labelKey,
        to: { query: { tab: group.id }, hash: '' },
        active: group.id === activeTab,
      }))
  const inTab = (partId: string) => {
    const group = groups.find(candidate => candidate.parts.includes(partId))
    return !group || group.id === activeTab
  }

  const stubs = {
    ...DEFAULT_STUBS,
    SharedSettingsPage: passthrough,
    SharedPageHeader: Vue.defineComponent({
      inheritAttrs: false,
      props: ['title', 'description', 'icon'],
      setup: props => () => Vue.h('header', {
        'data-testid': 'page-header',
        'data-title': props.title,
        'data-description': props.description,
        'data-icon': props.icon,
      }),
    }),
    SharedRouteTabs: Vue.defineComponent({
      inheritAttrs: false,
      props: ['items', 'ariaLabel'],
      setup: props => () => Vue.h(
        'nav',
        { 'data-testid': 'route-tabs', 'aria-label': props.ariaLabel },
        (props.items as Array<{ key: string; label: string; active: boolean }>).map(item =>
          Vue.h('a', { 'data-testid': item.key, 'data-active': String(item.active) }, item.label),
        ),
      ),
    }),
    SharedForbiddenState: Vue.defineComponent({ setup: () => () => Vue.h('div', { 'data-testid': 'forbidden' }) }),
    SharedPageState: Vue.defineComponent({
      inheritAttrs: false,
      props: ['loading', 'error'],
      setup: (props, { slots }) => () => Vue.h('div', { 'data-testid': 'page-state', 'data-error': props.error ? 'yes' : '' }, slots.default?.()),
    }),
  }
  const CompanyTaxCard = Vue.defineComponent({
    props: ['tax', 'vatNumber'],
    setup: props => () => Vue.h('section', {
      id: 'tax',
      'data-testid': 'company-tax-card',
      'data-vat': props.vatNumber === undefined ? 'unset' : props.vatNumber === null ? 'null' : props.vatNumber,
    }),
  })
  const noopCard = (id: string) => Vue.defineComponent({ setup: () => () => Vue.h('section', { 'data-testid': id }) })

  return renderShared(file, {}, {}, {
    stubs,
    globals: {
      useSettingsPage: () => ({
        parts: Vue.computed(() => options.visibleParts.map(id => ({ id }))),
        shows: (id: string) => options.visibleParts.includes(id),
        tabItems: Vue.computed(() => tabItems),
        inTab,
      }),
      useSettingsDomain: () => ({
        title: Vue.computed(() => 'settings.domains.company.title'),
        description: Vue.computed(() => 'settings.domains.company.description'),
        icon: Vue.computed(() => 'i-lucide-building-2'),
      }),
    },
    modules: {
      '@/components/settings/BrandingForm.vue': { __esModule: true, default: noopCard('branding-card') },
      '@/components/settings/CompanyHeaderCard.vue': { __esModule: true, default: noopCard('header-card') },
      '@/components/settings/CompanyProfileForm.vue': { __esModule: true, default: noopCard('profile-card') },
      '@/components/settings/CompanyTaxCard.vue': { __esModule: true, default: CompanyTaxCard },
      '@/composables/useBrandingAdmin': { useBrandingAdmin: () => ({ data: Vue.ref(options.brandingData ?? null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }) },
      '@/composables/useCompanyProfile': { useCompanyProfile: () => ({ data: Vue.ref(options.profile ?? null), isLoading: Vue.ref(false), error: Vue.ref(options.profileError ?? null), refetch: vi.fn() }) },
      '@/composables/useCompanyTax': { useCompanyTax: () => ({ data: Vue.ref(options.taxData ?? null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }) },
    },
  })
}

describe('settings/company page', () => {
  it('renders CompanyTaxCard with vatNumber=undefined for tax-only users when company profile is not loaded', async () => {
    const html = await renderPage({ visibleParts: ['tax'], profile: null, taxData: TAX })
    expect(html).toContain('data-testid="company-tax-card"')
    expect(html).toContain('data-vat="unset"')
    expect(html).not.toContain('data-testid="forbidden"')
    expect(html).not.toContain('data-testid="route-tabs"')
    expect(html.match(/id="tax"/g)).toHaveLength(1)
  })

  it('keeps CompanyTaxCard visible with vatNumber=undefined when company profile fails to load', async () => {
    const html = await renderPage({ visibleParts: ['profile', 'tax'], profile: null, profileError: new Error('boom'), taxData: TAX })
    expect(html).toContain('data-testid="company-tax-card"')
    expect(html).toContain('data-vat="unset"')
    expect(html.match(/id="tax"/g)).toHaveLength(1)
  })

  it('passes null when profile is loaded without a VAT number, and profile.vat when present', async () => {
    const emptyVat = await renderPage({ visibleParts: ['profile', 'tax'], profile: { vat: null }, taxData: TAX })
    expect(emptyVat).toContain('data-vat="null"')
    const html = await renderPage({ visibleParts: ['profile', 'tax'], profile: { vat: '300000000000003' }, taxData: TAX })
    expect(html).toContain('data-testid="company-tax-card"')
    expect(html).toContain('data-vat="300000000000003"')
  })

  it('renders the calm company domain header, two tabs ending with Settings, and opens Settings when #branding is targeted', async () => {
    const defaultHtml = await renderPage({
      visibleParts: ['profile', 'address', 'contact', 'tax', 'branding'],
      profile: { id: 1, name: 'Liwan', logo_url: null, vat: null },
      taxData: TAX,
      brandingData: { primary_color: '#0055ff' },
    })
    expect(defaultHtml).toContain('data-title="settings.domains.company.title"')
    expect(defaultHtml).toContain('data-description="settings.domains.company.description"')
    expect(defaultHtml).toContain('data-testid="settings-tab-identity" data-active="true"')
    expect(defaultHtml).toContain('data-testid="settings-tab-settings" data-active="false"')
    // Both tabs stay mounted (v-show) so drafts survive switching, with no MailDomainCard on company page.
    expect(defaultHtml).toContain('data-testid="profile-card"')
    expect(defaultHtml).toContain('data-testid="branding-card"')
    expect(defaultHtml).not.toContain('mail-domain')

    const brandingHtml = await renderPage({
      visibleParts: ['profile', 'address', 'contact', 'tax', 'branding'],
      profile: { id: 1, name: 'Liwan', logo_url: null, vat: null },
      taxData: TAX,
      brandingData: { primary_color: '#0055ff' },
      hash: '#branding',
    })
    expect(brandingHtml).toContain('data-testid="settings-tab-identity" data-active="false"')
    expect(brandingHtml).toContain('data-testid="settings-tab-settings" data-active="true"')
  })

  it('shows forbidden state when the user has no company parts', async () => {
    const html = await renderPage({ visibleParts: [] })
    expect(html).toContain('data-testid="forbidden"')
  })
})
