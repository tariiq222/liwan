import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, nextTick, ref, watch, type SetupContext } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { pageStateStub } from '@liwan/ui/test/helpers/renderShared'
import { revealSettingsCard, settingsPartId } from '@liwan/ui/app/composables/settingsReveal'
import manifest from '../../../../../modules/finance/manifest'
import { settingsActiveGroup, settingsPageForPath, settingsPartTarget, visibleSettingsGroups } from '../../../../../composables/nav/settingsSections'
import { visibleSettingsPages } from '../../../../../composables/nav/shellModules'
import FinanceSettingsPage from '../index.vue'

const { visits, stubComponent, anchorStub, mockSetupData, mockSetupRead, mockSettingsData, mockPresetsData } = vi.hoisted(() => ({
  // SSR renders one tab; `all` stands for a page whose tabs were all visited (first-visit mounting has its own test).
  visits: { all: false },
  stubComponent: (tag: string) => ({
    inheritAttrs: false,
    render(this: { $attrs: Record<string, unknown> }) {
      return h('div', { 'data-stub': tag, ...this.$attrs })
    },
  }),
  // Mirrors SharedSettingsCard / SharedSettingsList root anchor semantics (`id` + `.liwan-settings-anchor`).
  anchorStub: (tag: string, id: string) => ({
    inheritAttrs: false,
    render(this: { $attrs: Record<string, unknown> }) {
      return h('section', { id, class: 'liwan-settings-anchor', 'data-stub': tag, ...this.$attrs })
    },
  }),
  mockSetupData: { value: null as Record<string, unknown> | null },
  mockSetupRead: { loading: false, error: null as Error | null },
  mockSettingsData: { value: null as Record<string, unknown> | null },
  mockPresetsData: { value: null as Record<string, unknown> | null },
}))

// vitest has no `@` alias, so the page's import is served the real composable from its relative path.
vi.mock('@/composables/settings/useVisitedSettingsParts', async () => {
  const actual = await import('../../../../../composables/settings/useVisitedSettingsParts')
  return {
    useVisitedSettingsParts: (...[parts, inTab]: Parameters<typeof actual.useVisitedSettingsParts>) => visits.all
      ? () => true
      : actual.useVisitedSettingsParts(parts, inTab),
  }
})
vi.mock('@/components/access/branches/BranchStrictCard.vue', () => ({
  default: {
    inheritAttrs: false,
    props: ['scope'],
    render(this: { scope?: string; $attrs: Record<string, unknown> }) {
      return h('section', {
        id: `branch-strict-${this.scope ?? 'finance'}`,
        class: 'liwan-settings-anchor',
        'data-stub': 'BranchStrictCard',
        ...this.$attrs,
      })
    },
  },
}))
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
vi.mock('@/components/finance/governance/zatcaOnboarding', () => ({ ZATCA_JOURNAL_TONE: {} }))
vi.mock('@/components/finance/FiscalHardLockCard.vue', () => ({ default: anchorStub('FiscalHardLockCard', 'setup-hard-lock') }))
vi.mock('@/components/finance/FiscalSetupCard.vue', () => ({ default: anchorStub('FiscalSetupCard', 'setup-fiscal') }))
vi.mock('@/components/finance/settings/FinanceModulesCard.vue', () => ({ default: anchorStub('FinanceModulesCard', 'modules') }))
vi.mock('@/components/finance/settings/FinancePresetsCard.vue', () => ({ default: anchorStub('FinancePresetsCard', 'presets') }))
vi.mock('@/components/finance/settings/FinanceApprovalPolicyCard.vue', () => ({ default: anchorStub('FinanceApprovalPolicyCard', 'approvals') }))
vi.mock('@/components/finance/settings/FinanceBankReconcileCard.vue', () => ({ default: anchorStub('FinanceBankReconcileCard', 'bank-reconcile') }))
vi.mock('@/components/finance/settings/FinanceBankImportCard.vue', () => ({ default: anchorStub('FinanceBankImportCard', 'bank-import') }))
vi.mock('@/components/finance/settings/FinanceChequesSettingsCard.vue', () => ({ default: anchorStub('FinanceChequesSettingsCard', 'cheques') }))
vi.mock('@/components/finance/settings/FinancePaymentRemindersCard.vue', () => ({ default: anchorStub('FinancePaymentRemindersCard', 'payment-reminders') }))
vi.mock('@/components/finance/settings/FinanceVendorWithholdingCard.vue', () => ({ default: anchorStub('FinanceVendorWithholdingCard', 'vendor-withholding') }))
vi.mock('@/components/finance/settings/FinanceCreditLimitCard.vue', () => ({ default: anchorStub('FinanceCreditLimitCard', 'credit-limits') }))
vi.mock('@/components/finance/settings/FinanceLockedPeriodCard.vue', () => ({ default: anchorStub('FinanceLockedPeriodCard', 'locked-period') }))
vi.mock('@/components/finance/settings/FinanceCurrencyCard.vue', () => ({ default: anchorStub('FinanceCurrencyCard', 'currency') }))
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
    isLoading: { get value() { return mockSetupRead.loading } },
    error: { get value() { return mockSetupRead.error } },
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
  visits.all = false
  mockSetupData.value = null
  mockSettingsData.value = null
  mockPresetsData.value = null
  mockSetupRead.loading = false
  mockSetupRead.error = null
  vi.unstubAllGlobals()
})

async function renderPage(opts: {
  capabilities?: string[]
  sections?: Record<string, boolean>
  tab?: string
  hash?: string
  hydrated?: boolean
  canManage?: boolean
  multiCurrency?: boolean
  setupRead?: 'loading' | 'failed'
}) {
  const capabilities = opts.capabilities ?? ALL_CAPABILITIES
  const identity = {
    capabilities,
    platform: FEATURES,
    ...(opts.sections ? { sections: opts.sections } : {}),
  }
  const hydratedState = ref(opts.hydrated ?? true)
  const route = {
    query: opts.tab !== undefined ? { tab: opts.tab } : {},
    hash: opts.hash ?? '',
  }
  const replace = vi.fn(async () => undefined)
  const entry = visibleSettingsPages(identity).find(({ page }) => page.id === 'finance')
  const parts = computed(() => entry?.parts ?? [])
  const groups = computed(() => visibleSettingsGroups(entry?.page.groups, parts.value.map(part => part.id)))
  const activeTab = computed(() => settingsActiveGroup(groups.value, hydratedState.value ? route.hash : '', route.query.tab))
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
    company: { name: 'شركة المثال', vat: '300000000000003', vat_registered: true, company_registry: '1010', street: 'شارع', city: 'الرياض', state: { name: 'الرياض' }, country: { name: 'السعودية' }, currency: 'SAR' },
    chart: { loaded: true, template: 'sa', accounts_count: 42 },
    journals: { sale: 1, purchase: 1, bank: 1, cash: 1 },
    taxes: { sale_count: 2, purchase_count: 2, vat_15_present: true },
    zatca: { api_mode: 'sandbox', private_key_present: true, onboarded: true, journals: [] },
  }
  if (opts.setupRead) {
    mockSetupData.value = null
    mockSetupRead.loading = opts.setupRead === 'loading'
    mockSetupRead.error = opts.setupRead === 'failed' ? new Error('setup failed') : null
  }
  mockSettingsData.value = {
    can_manage: opts.canManage ?? true,
    modules: { multi_currency: opts.multiCurrency ?? true },
    revision: 1,
  }
  mockPresetsData.value = { items: [] }

  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  // `createSSRApp` skips client `flush: 'post'` watchers; flush synchronously when simulating a hydrated client so
  // `router.replace` query alignment is verified alongside SSR rendering.
  vi.stubGlobal('watch', ((source: unknown, cb: unknown, options?: { flush?: string; immediate?: boolean }) =>
    watch(source as never, cb as never, hydratedState.value && options?.flush === 'post' ? { ...options, flush: 'sync' } : options as never)) as typeof watch)
  vi.stubGlobal('useRoute', () => route)
  vi.stubGlobal('useRouter', () => ({ replace }))
  vi.stubGlobal('useHydrated', () => hydratedState)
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
    .component('SharedPageState', pageStateStub)
    .component('SharedRecordSection', pass('SharedRecordSection'))
    .component('SharedPropertiesPanel', pass('SharedPropertiesPanel'))
    .component('SharedPropertyRow', pass('SharedPropertyRow'))
    .component('SharedStatusBadge', pass('SharedStatusBadge'))
    .component('UAlert', pass('UAlert'))

  const html = await renderToString(app)
  await nextTick()
  return { html, replace }
}

interface ParsedElement {
  id: string
  anchor: boolean
  hidden: boolean
  parentElement: ParsedElement | null
  closest: (selector: string) => ParsedElement | null
  getClientRects: () => unknown[]
}

/** Minimal HTML tree parser for testing DOM id uniqueness and `settingsReveal` anchor/visibility walks. */
function parseElements(html: string) {
  const byId = new Map<string, ParsedElement>()
  const ids: string[] = []
  const stack: ParsedElement[] = []
  const VOID = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'])
  const tagPattern = /<(\/?)([a-zA-Z][\w-]*)([^<>]*?)(\/?)>/g
  for (const match of html.matchAll(tagPattern)) {
    const [, closing, rawTag, attrs = '', selfClosing] = match
    const tag = rawTag!.toLowerCase()
    if (closing) {
      stack.pop()
      continue
    }
    const id = /\bid="([^"]+)"/.exec(attrs)?.[1] ?? ''
    const className = /\bclass="([^"]+)"/.exec(attrs)?.[1] ?? ''
    const style = /\bstyle="([^"]+)"/.exec(attrs)?.[1] ?? ''
    const parent = stack.at(-1) ?? null
    const hidden = Boolean(parent?.hidden || /display\s*:\s*none/i.test(style))
    const anchor = Boolean(id && className.split(/\s+/).includes('liwan-settings-anchor'))
    const node: ParsedElement = {
      id,
      anchor,
      hidden,
      parentElement: parent,
      closest(selector: string) {
        if (selector !== '.liwan-settings-anchor[id]') return null
        for (let cur: ParsedElement | null = node; cur; cur = cur.parentElement) if (cur.anchor) return cur
        return null
      },
      getClientRects: () => (hidden ? [] : [{}]),
    }
    if (id) {
      ids.push(id)
      if (!byId.has(id)) byId.set(id, node)
    }
    if (!selfClosing && !VOID.has(tag)) stack.push(node)
  }
  return { ids, byId }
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

  it('renders all 8 CRUD list links at the top of Tab 1 (accounts) and leaves unvisited tabs unmounted', async () => {
    const { html } = await renderPage({ tab: 'accounts' })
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

    // Tab 1 lists card is visible (not display:none); Tab 2 compliance policies and Tab 3 settings are not mounted yet.
    expect(html).toMatch(/id="finance-lists"[^>]*data-testid="finance-lists-nav"/)
    expect(html).not.toMatch(/id="finance-lists"[^>]*style="display:none;"/)
    expect(html).not.toContain('data-testid="finance-compliance-policies"')
    expect(html).not.toContain('data-testid="finance-sections"')
  })

  it('shows compliance & operations cards on Tab 2 and hides Tab 1 and Tab 3', async () => {
    const { html } = await renderPage({ tab: 'compliance' })
    expect(html).toMatch(/id="finance-lists"[^>]*style="display:none;"/)
    expect(html).not.toContain('id="setup"')
    expect(html).not.toContain('data-testid="finance-sections"')
    expect(html).not.toMatch(/id="zatca"[^>]*style="display:none;"/)
    expect(html).not.toMatch(/id="closing"[^>]*style="display:none;"/)
    expect(html).not.toMatch(/id="audit"[^>]*style="display:none;"/)
    expect(html).not.toMatch(/data-testid="finance-compliance-policies"[^>]*style="display:none;"/)
    expect(html).toContain('data-stub="FinanceApprovalPolicyCard"')
    expect(html).toContain('data-stub="FinanceVendorWithholdingCard"')
    expect(html).toContain('data-stub="FinancePaymentRemindersCard"')
    expect(html).toContain('data-stub="FinanceCreditLimitCard"')
  })

  it('gives the amount cards the company currency of the setup read', async () => {
    const { html } = await renderPage({ tab: 'compliance' })
    expect(html).toMatch(/data-stub="FinanceApprovalPolicyCard"[^>]*currency="SAR"/)
    expect(html).toMatch(/data-stub="FinanceCreditLimitCard"[^>]*currency="SAR"/)
  })

  it.each([
    { setupRead: 'loading', state: 'page-state-loading' },
    { setupRead: 'failed', state: 'page-state-error' },
  ] as const)('shows no amount card and no assumed currency while the setup read is $setupRead', async ({ setupRead, state }) => {
    const { html } = await renderPage({ tab: 'compliance', setupRead })
    expect(html).not.toContain('SAR')
    expect(html).not.toContain('data-stub="FinanceApprovalPolicyCard"')
    expect(html).not.toContain('data-stub="FinanceCreditLimitCard"')
    expect(html).toContain('data-stub="FinanceBankImportCard"')
    expect(html).toContain(`data-testid="${state}"`)
  })

  it('shows Tab 3 (settings) read-only without the presets capability', async () => {
    const readOnlyCaps = ALL_CAPABILITIES.filter(cap => cap !== 'finance.setup.manage')
    const { html } = await renderPage({ capabilities: readOnlyCaps, tab: 'settings', canManage: false })
    expect(html).toContain('data-testid="finance-sections-readonly"')
    expect(html).not.toContain('data-stub="FinancePresetsCard"')
    expect(html).toContain('data-stub="FinanceModulesCard"')
    expect(html).toContain('data-stub="BranchStrictCard"')
  })

  it('omits CRUD list rows whose capability or optional section is disabled', async () => {
    const { html } = await renderPage({
      capabilities: ['finance.accounts.read', 'finance.zatca.read'],
      tab: 'accounts',
    })
    expect(html).toContain('data-testid="finance-list-accounts"')
    expect(html).not.toContain('data-testid="finance-list-journals"')
    expect(html).not.toContain('data-testid="finance-list-currencies"')
    expect(html).not.toMatch(/id="finance-lists"[^>]*style="display:none;"/)

    const { html: onCompliance } = await renderPage({
      capabilities: ['finance.accounts.read', 'finance.zatca.read'],
      tab: 'compliance',
    })
    expect(onCompliance).toMatch(/id="finance-lists"[^>]*style="display:none;"/)
    expect(onCompliance).not.toMatch(/id="zatca"[^>]*style="display:none;"/)
  })

  it('renders zero duplicate DOM ids across all tabs and cards', async () => {
    visits.all = true
    const { html } = await renderPage({ tab: 'accounts' })
    const { ids } = parseElements(html)
    const duplicates = ids.filter((id, index) => ids.indexOf(id) !== index)
    expect(duplicates).toEqual([])
    expect(ids).toEqual(expect.arrayContaining([
      'setup', 'setup-fiscal', 'setup-hard-lock', 'analytic',
      'zatca', 'closing', 'audit', 'approvals', 'vendor-withholding',
      'bank-import', 'bank-reconcile', 'locked-period', 'cheques',
      'payment-reminders', 'credit-limits',
      'presets', 'modules', 'currency', 'branch-strict-finance',
    ]))
  })

  it.each([
    { cardId: 'vendor-withholding', startTab: 'accounts', expectedTab: 'compliance' },
    { cardId: 'payment-reminders', startTab: 'accounts', expectedTab: 'compliance' },
    { cardId: 'branch-strict-finance', startTab: 'accounts', expectedTab: 'settings' },
    { cardId: 'branch-strict-finance', startTab: 'compliance', expectedTab: 'settings' },
    { cardId: 'approvals', startTab: 'accounts', expectedTab: 'compliance' },
    { cardId: 'credit-limits', startTab: 'accounts', expectedTab: 'compliance' },
    { cardId: 'setup-fiscal', startTab: 'compliance', expectedTab: 'accounts' },
  ] as const)(
    'reveals hidden card #$cardId from Tab $startTab via revealSettingsCard onto Tab $expectedTab',
    async ({ cardId, startTab, expectedTab }) => {
      visits.all = true
      const { html: beforeHtml } = await renderPage({ tab: startTab })
      const { byId } = parseElements(beforeHtml)
      const card = byId.get(cardId)
      expect(card, cardId).toBeDefined()
      expect(card!.hidden, `${cardId} should start hidden on ${startTab}`).toBe(true)

      const opened: string[] = []
      await revealSettingsCard(cardId, {
        doc: { getElementById: id => (byId.get(id) ?? null) as unknown as HTMLElement | null },
        open: async (hash) => { opened.push(hash) },
      })
      expect(opened).toHaveLength(1)
      expect(opened[0]).toBe(`#${settingsPartId(card as unknown as Element)}`)

      // Re-render with the exact hash `revealSettingsCard` pushed while `query.tab` still holds `startTab`.
      const { html: afterHtml, replace } = await renderPage({ tab: startTab, hash: opened[0], hydrated: true })
      const after = parseElements(afterHtml)
      expect(after.byId.get(cardId)?.hidden, `${cardId} must be visible after reveal`).toBe(false)
      expect(afterHtml).toContain(`data-testid="settings-tab-${expectedTab}" data-active="true"`)
      expect(afterHtml).toContain(`data-testid="settings-tab-${startTab}" data-active="false"`)
      if (opened[0] === `#${cardId}` && !['approvals', 'credit-limits'].includes(cardId)) {
        expect(replace).toHaveBeenCalledWith({ query: { tab: expectedTab }, hash: opened[0] })
      } else {
        expect(replace).not.toHaveBeenCalled()
      }
    },
  )

  it.each([
    { hash: '#payment-reminders', cardId: 'payment-reminders', expectedTab: 'compliance' },
    { hash: '#vendor-withholding', cardId: 'vendor-withholding', expectedTab: 'compliance' },
    { hash: '#bank-import', cardId: 'bank-import', expectedTab: 'compliance' },
    { hash: '#bank-reconcile', cardId: 'bank-reconcile', expectedTab: 'compliance' },
    { hash: '#locked-period', cardId: 'locked-period', expectedTab: 'compliance' },
    { hash: '#cheques', cardId: 'cheques', expectedTab: 'compliance' },
    { hash: '#branch-strict-finance', cardId: 'branch-strict-finance', expectedTab: 'settings' },
  ] as const)(
    'opens owning tab $expectedTab for direct link /settings/apps/finance$hash without a ?tab query',
    async ({ hash, cardId, expectedTab }) => {
      const { html, replace } = await renderPage({ hash, hydrated: true })
      const { byId } = parseElements(html)
      expect(byId.get(cardId)?.hidden).toBe(false)
      expect(html).toContain(`data-testid="settings-tab-${expectedTab}" data-active="true"`)
      expect(html).toMatch(/id="finance-lists"[^>]*style="display:none;"/)
      expect(replace).toHaveBeenCalledWith({ query: { tab: expectedTab }, hash })

      // Already-aligned `?tab=` avoids redundant router.replace calls.
      const { replace: alreadyAligned } = await renderPage({ tab: expectedTab, hash, hydrated: true })
      expect(alreadyAligned).not.toHaveBeenCalled()
    },
  )

  it('respects capabilities, SSR hydration safety, and unknown/prototype hashes', async () => {
    // Without finance.setup.read, sub-card hashes owned by approvals/modules must not switch away from Tab 1.
    const { html: noSetup, replace: noSetupReplace } = await renderPage({
      capabilities: ['finance.accounts.read', 'finance.zatca.read'],
      hash: '#payment-reminders',
      hydrated: true,
    })
    expect(noSetup).toContain('data-testid="settings-tab-accounts" data-active="true"')
    expect(noSetup).not.toMatch(/id="finance-lists"[^>]*style="display:none;"/)
    expect(noSetupReplace).not.toHaveBeenCalled()

    // Before hydration (SSR), hash must not change the server-rendered tab.
    const { html: preHydrate, replace: preHydrateReplace } = await renderPage({
      tab: 'accounts',
      hash: '#payment-reminders',
      hydrated: false,
    })
    expect(preHydrate).toContain('data-testid="settings-tab-accounts" data-active="true"')
    expect(preHydrate).not.toContain('data-testid="finance-compliance-policies"')
    expect(preHydrateReplace).not.toHaveBeenCalled()

    // Prototype keys and malformed percent-encodings fall back safely.
    for (const hash of ['#toString', '#__proto__', '#%E0%A4%A']) {
      const { html } = await renderPage({ tab: 'accounts', hash, hydrated: true })
      expect(html, hash).toContain('data-testid="settings-tab-accounts" data-active="true"')
    }
  })
})
