import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref, type SetupContext } from 'vue'
import { renderToString } from 'vue/server-renderer'
import manifest from '../../../../../modules/finance/manifest'
import { settingsActiveGroup, settingsPageForPath, settingsPartTarget, visibleSettingsGroups } from '../../../../../composables/nav/settingsSections'
import { visibleSettingsPages } from '../../../../../composables/nav/shellModules'
import FinanceSettingsPage from '../index.vue'

const { stubComponent, mockSetupData, mockSettingsData, mockPresetsData } = vi.hoisted(() => ({
  stubComponent: (tag: string) => ({
    inheritAttrs: false,
    render(this: { $attrs: Record<string, unknown> }) {
      return h('div', { 'data-stub': tag, ...this.$attrs })
    },
  }),
  mockSetupData: { value: null as Record<string, unknown> | null },
  mockSettingsData: { value: null as Record<string, unknown> | null },
  mockPresetsData: { value: null as Record<string, unknown> | null },
}))

vi.mock('@/components/access/branches/BranchStrictCard.vue', () => ({ default: stubComponent('BranchStrictCard') }))
vi.mock('@/components/settings/SettingsPreviewCard.vue', () => ({
  default: {
    inheritAttrs: false,
    setup(_: unknown, { attrs, slots }: SetupContext) {
      return () => h('div', { 'data-stub': 'SettingsPreviewCard', ...attrs }, slots.default?.())
    },
  },
}))
vi.mock('@/components/finance/SetupChecklist.vue', () => ({ default: stubComponent('SetupChecklist') }))
vi.mock('@/components/finance/analytic/AnalyticAccountsSection.vue', () => ({ default: stubComponent('AnalyticAccountsSection') }))
vi.mock('@/components/finance/analytic/AnalyticPlansSection.vue', () => ({ default: stubComponent('AnalyticPlansSection') }))
vi.mock('@/components/finance/governance/AuditPreview.vue', () => ({ default: stubComponent('AuditPreview') }))
vi.mock('@/components/finance/governance/ClosingView.vue', () => ({ default: stubComponent('ClosingView') }))
vi.mock('@/components/finance/governance/ZatcaView.vue', () => ({ default: stubComponent('ZatcaView') }))
vi.mock('@/components/finance/FiscalHardLockCard.vue', () => ({ default: stubComponent('FiscalHardLockCard') }))
vi.mock('@/components/finance/FiscalSetupCard.vue', () => ({ default: stubComponent('FiscalSetupCard') }))
vi.mock('@/components/finance/settings/FinanceModulesCard.vue', () => ({ default: stubComponent('FinanceModulesCard') }))
vi.mock('@/components/finance/settings/FinancePresetsCard.vue', () => ({ default: stubComponent('FinancePresetsCard') }))
vi.mock('@/components/finance/settings/FinanceApprovalPolicyCard.vue', () => ({ default: stubComponent('FinanceApprovalPolicyCard') }))
vi.mock('@/components/finance/settings/FinanceBankReconcileCard.vue', () => ({ default: stubComponent('FinanceBankReconcileCard') }))
vi.mock('@/components/finance/settings/FinanceBankImportCard.vue', () => ({ default: stubComponent('FinanceBankImportCard') }))
vi.mock('@/components/finance/settings/FinanceChequesSettingsCard.vue', () => ({ default: stubComponent('FinanceChequesSettingsCard') }))
vi.mock('@/components/finance/settings/FinancePaymentRemindersCard.vue', () => ({ default: stubComponent('FinancePaymentRemindersCard') }))
vi.mock('@/components/finance/settings/FinanceVendorWithholdingCard.vue', () => ({ default: stubComponent('FinanceVendorWithholdingCard') }))
vi.mock('@/components/finance/settings/FinanceCreditLimitCard.vue', () => ({ default: stubComponent('FinanceCreditLimitCard') }))
vi.mock('@/components/finance/settings/FinanceLockedPeriodCard.vue', () => ({ default: stubComponent('FinanceLockedPeriodCard') }))
vi.mock('@/components/finance/settings/FinanceCurrencyCard.vue', () => ({ default: stubComponent('FinanceCurrencyCard') }))
vi.mock('@/composables/finance/financeSetupSteps', () => ({
  financeSetupProgress: () => ({ done: 4, total: 5 }),
}))
vi.mock('@/composables/finance/financeFiscalSetup', () => ({
  financeSetupScopeToken: () => '1:1:1',
}))

vi.mock('@/composables/finance/useFinanceSetup', () => ({
  useFinanceSetup: () => ({
    data: mockSetupData,
    scope: { value: { userId: 1, companyId: 1, policyVersion: 1 } },
    isLoading: { value: false },
    error: { value: null },
    refetch: vi.fn(),
  }),
}))
vi.mock('@/composables/finance/useFinanceSettings', () => ({
  useFinanceSettings: () => ({
    data: mockSettingsData,
    isLoading: { value: false },
    error: { value: null },
    refetch: vi.fn(),
  }),
  useFinancePresets: () => ({
    data: mockPresetsData,
    isLoading: { value: false },
    error: { value: null },
    refetch: vi.fn(),
  }),
}))

const ALL_CAPABILITIES = [
  'finance.setup.read', 'finance.setup.manage',
  'finance.accounts.read', 'finance.journals.read', 'finance.taxes.read',
  'finance.payment_terms.read', 'finance.assets.read', 'finance.bank.read',
  'finance.currency.read', 'finance.analytic.read',
  'finance.closing.read', 'finance.zatca.read', 'finance.audit.read',
]
const FEATURES = { readable_features: ['finance.enabled'], writable_features: ['finance.enabled'] }

afterEach(() => {
  mockSetupData.value = null
  mockSettingsData.value = null
  mockPresetsData.value = null
  vi.unstubAllGlobals()
})

async function renderPage(opts: {
  capabilities?: string[]
  sections?: Record<string, boolean>
  tab?: string
  hash?: string
  canManage?: boolean
  multiCurrency?: boolean
}) {
  const capabilities = opts.capabilities ?? ALL_CAPABILITIES
  const identity = {
    capabilities,
    platform: FEATURES,
    ...(opts.sections ? { sections: opts.sections } : {}),
  }
  const entry = visibleSettingsPages(identity).find(({ page }) => page.id === 'finance')
  const parts = computed(() => entry?.parts ?? [])
  const groups = computed(() => visibleSettingsGroups(entry?.page.groups, parts.value.map(part => part.id)))
  const activeTab = computed(() => settingsActiveGroup(groups.value, opts.hash ?? '', opts.tab))
  const inTab = (partId: string) => {
    const group = groups.value.find(candidate => candidate.parts.includes(partId))
    return !group || group.id === activeTab.value
  }
  const shows = (partId: string) => parts.value.some(part => part.id === partId)
  const tabItems = computed(() => groups.value.length < 2 ? [] : groups.value.map(group => ({
    key: `settings-tab-${group.id}`,
    label: group.labelKey,
    to: { query: { tab: group.id }, hash: '' },
    active: group.id === activeTab.value,
  })))

  mockSetupData.value = {
    ready: true,
    company: { name: 'شركة المثال', vat: '300000000000003', company_registry: '1010', street: 'شارع', city: 'الرياض', state: { name: 'الرياض' }, country: { name: 'السعودية' }, currency: 'SAR' },
    chart: { loaded: true, template: 'sa', accounts_count: 42 },
    journals: { sale: 1, purchase: 1, bank: 1, cash: 1 },
    taxes: { sale_count: 2, purchase_count: 2, vat_15_present: true },
    zatca: { api_mode: 'sandbox', private_key_present: true, onboarded: true, journals: [] },
  }
  mockSettingsData.value = {
    can_manage: opts.canManage ?? true,
    modules: { multi_currency: opts.multiCurrency ?? true },
    revision: 1,
  }
  mockPresetsData.value = { items: [] }

  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useAccess', () => ({ can: (cap: string) => capabilities.includes(cap) }))
  vi.stubGlobal('useSettingsPage', () => ({ parts, groups, activeTab, tabItems, inTab, shows }))
  vi.stubGlobal('useSettingsDomain', () => ({
    title: computed(() => 'settings.domains.finance.title'),
    description: computed(() => 'settings.domains.finance.description'),
    icon: computed(() => 'i-lucide-landmark'),
  }))

  const pass = (tag: string) => defineComponent({
    inheritAttrs: false,
    setup(_, { attrs, slots }) {
      return () => h('div', { 'data-comp': tag, ...attrs }, slots.default?.())
    },
  })

  const app = createSSRApp(FinanceSettingsPage)
  app.component('SharedSettingsPage', pass('SharedSettingsPage'))
    .component('SharedPageHeader', defineComponent({
      props: ['title', 'description', 'icon', 'tags'],
      setup(p) {
        return () => h('header', { 'data-comp': 'SharedPageHeader', 'data-title': p.title, 'data-description': p.description, 'data-icon': p.icon })
      },
    }))
    .component('SharedForbiddenState', pass('SharedForbiddenState'))
    .component('SharedRouteTabs', defineComponent({
      props: ['items', 'ariaLabel'],
      setup(p) {
        return () => h('nav', { 'data-comp': 'SharedRouteTabs', 'aria-label': p.ariaLabel }, p.items.map((item: { key: string; label: string; active: boolean }) => h('a', { key: item.key, 'data-testid': item.key, 'data-active': String(item.active) }, item.label)))
      },
    }))
    .component('SharedSettingsNavList', defineComponent({
      inheritAttrs: false,
      props: ['id', 'title', 'testId'],
      setup(p, { attrs, slots }) {
        return () => h('section', { id: p.id, 'data-testid': p.testId, 'data-title': p.title, ...attrs }, slots.default?.())
      },
    }))
    .component('SharedSettingsNavRow', defineComponent({
      props: ['label', 'summary', 'icon', 'tint', 'to', 'testId'],
      setup(p) {
        return () => h('a', { 'data-testid': p.testId, href: String(p.to), 'data-icon': p.icon, 'data-tint': p.tint, 'data-summary': p.summary }, p.label)
      },
    }))
    .component('SharedPageState', pass('SharedPageState'))
    .component('SharedRecordSection', pass('SharedRecordSection'))
    .component('SharedPropertiesPanel', pass('SharedPropertiesPanel'))
    .component('SharedPropertyRow', pass('SharedPropertyRow'))
    .component('SharedStatusBadge', pass('SharedStatusBadge'))
    .component('UAlert', pass('UAlert'))

  return renderToString(app)
}

describe('finance settings 3-tab structure', () => {
  it('defines 3 calm tabs ending with Settings and preserves every part id', () => {
    const groups = manifest.settings?.groups ?? []
    expect(groups.map(group => [group.id, group.labelKey])).toEqual([
      ['accounts', 'settings.domains.finance.tabs.accounts'],
      ['compliance', 'settings.domains.finance.tabs.compliance'],
      ['settings', 'settings.domains.finance.tabs.settings'],
    ])
    const partIds = manifest.settings?.parts.map(part => part.id) ?? []
    const groupedIds = groups.flatMap(group => group.parts)
    expect(groupedIds.sort()).toEqual([...partIds].sort())
    expect(groupedIds).toHaveLength(partIds.length)
  })

  it('routes anchor links and legacy tab query parameters onto the owning tab', () => {
    const groups = manifest.settings?.groups ?? []
    expect(settingsActiveGroup(groups, '', undefined)).toBe('accounts')
    expect(settingsActiveGroup(groups, '#setup-fiscal', 'setup')).toBe('accounts')
    expect(settingsActiveGroup(groups, '#analytic', 'accounting')).toBe('accounts')
    expect(settingsActiveGroup(groups, '#zatca', 'zatca')).toBe('compliance')
    expect(settingsActiveGroup(groups, '#closing', 'accounting')).toBe('compliance')
    expect(settingsActiveGroup(groups, '#audit', 'audit')).toBe('compliance')
    expect(settingsActiveGroup(groups, '#approvals', 'sections')).toBe('compliance')
    expect(settingsActiveGroup(groups, '#credit-limits', 'accounting')).toBe('compliance')
    expect(settingsActiveGroup(groups, '#modules', 'sections')).toBe('settings')
    expect(settingsActiveGroup(groups, '#presets', 'sections')).toBe('settings')
    expect(settingsActiveGroup(groups, '#currency', 'sections')).toBe('settings')

    const financePage = settingsPageForPath('/settings/apps/finance')!
    const byId = (id: string) => financePage.parts.find(part => part.id === id)!
    expect(settingsPartTarget(financePage, byId('accounts'))).toBe('/settings/apps/finance/accounts')
    expect(settingsPartTarget(financePage, byId('zatca'))).toEqual({ path: '/settings/apps/finance', query: { tab: 'compliance' }, hash: '#zatca' })
    expect(settingsPartTarget(financePage, byId('modules'))).toEqual({ path: '/settings/apps/finance', query: { tab: 'settings' }, hash: '#modules' })
  })

  it('renders all 8 CRUD list links at the top of Tab 1 (accounts) and keeps other tabs hidden via v-show', async () => {
    const html = await renderPage({ tab: 'accounts' })
    expect(html).toContain('data-title="settings.domains.finance.title"')
    expect(html).toContain('data-description="settings.domains.finance.description"')
    expect(html).toContain('data-testid="finance-lists-nav"')

    const expectedLists: Array<[string, string, string]> = [
      ['accounts', '/settings/apps/finance/accounts', 'emerald'],
      ['journals', '/settings/apps/finance/journals', 'blue'],
      ['taxes', '/settings/apps/finance/taxes', 'amber'],
      ['fiscal-positions', '/settings/apps/finance/fiscal-positions', 'indigo'],
      ['payment-terms', '/settings/apps/finance/payment-terms', 'teal'],
      ['asset-profiles', '/settings/apps/finance/asset-profiles', 'violet'],
      ['reconcile-models', '/settings/apps/finance/reconcile-models', 'sky'],
      ['currencies', '/settings/apps/finance/currencies', 'emerald'],
    ]
    for (const [id, href, tint] of expectedLists) {
      expect(html, id).toContain(`data-testid="finance-list-${id}"`)
      expect(html, id).toContain(`href="${href}"`)
      expect(html, id).toContain(`data-tint="${tint}"`)
    }

    // Tab 1 lists card is visible (not display:none), while Tab 2 compliance policies and Tab 3 settings are v-show hidden.
    expect(html).toMatch(/id="finance-lists"[^>]*data-testid="finance-lists-nav"/)
    expect(html).not.toMatch(/id="finance-lists"[^>]*style="display:none;"/)
    expect(html).toMatch(/data-testid="finance-compliance-policies"[^>]*style="display:none;"/)
    expect(html).toMatch(/data-testid="finance-sections"[^>]*style="display:none;"/)
  })

  it('shows compliance & operations cards on Tab 2 and hides Tab 1 and Tab 3', async () => {
    const html = await renderPage({ tab: 'compliance' })
    expect(html).toMatch(/id="finance-lists"[^>]*style="display:none;"/)
    expect(html).toMatch(/id="setup"[^>]*style="display:none;"/)
    expect(html).toMatch(/data-testid="finance-sections"[^>]*style="display:none;"/)
    expect(html).not.toMatch(/id="zatca"[^>]*style="display:none;"/)
    expect(html).not.toMatch(/id="closing"[^>]*style="display:none;"/)
    expect(html).not.toMatch(/id="audit"[^>]*style="display:none;"/)
    expect(html).not.toMatch(/data-testid="finance-compliance-policies"[^>]*style="display:none;"/)
    expect(html).toContain('data-stub="FinanceApprovalPolicyCard"')
    expect(html).toContain('data-stub="FinanceVendorWithholdingCard"')
    expect(html).toContain('data-stub="FinancePaymentRemindersCard"')
    expect(html).toContain('data-stub="FinanceCreditLimitCard"')
  })

  it('keeps Tab 3 (settings) hidden on Tab 1 even for read-only users without presets capability', async () => {
    const readOnlyCaps = ALL_CAPABILITIES.filter(cap => cap !== 'finance.setup.manage')
    const html = await renderPage({ capabilities: readOnlyCaps, tab: 'accounts', canManage: false })
    expect(html).toMatch(/data-testid="finance-sections"[^>]*style="display:none;"/)
    expect(html).toContain('data-testid="finance-sections-readonly"')
    expect(html).not.toContain('data-stub="FinancePresetsCard"')
    expect(html).toContain('data-stub="FinanceModulesCard"')
    expect(html).toContain('data-stub="BranchStrictCard"')
  })

  it('omits CRUD list rows whose capability or optional section is disabled', async () => {
    const html = await renderPage({
      capabilities: ['finance.accounts.read', 'finance.zatca.read'],
      tab: 'accounts',
    })
    expect(html).toContain('data-testid="finance-list-accounts"')
    expect(html).not.toContain('data-testid="finance-list-journals"')
    expect(html).not.toContain('data-testid="finance-list-currencies"')
    expect(html).not.toMatch(/id="finance-lists"[^>]*style="display:none;"/)

    const onCompliance = await renderPage({
      capabilities: ['finance.accounts.read', 'finance.zatca.read'],
      tab: 'compliance',
    })
    expect(onCompliance).toMatch(/id="finance-lists"[^>]*style="display:none;"/)
    expect(onCompliance).not.toMatch(/id="zatca"[^>]*style="display:none;"/)
  })
})
