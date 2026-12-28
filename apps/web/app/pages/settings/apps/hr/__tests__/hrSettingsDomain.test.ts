import { useVisitedSettingsParts } from '../../../../../composables/settings/useVisitedSettingsParts'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import hrManifest from '../../../../../modules/hr/manifest'
import {
  settingsActiveGroup,
  settingsPages,
  settingsPartPath,
  visibleSettingsGroups,
} from '../../../../../composables/nav/settingsSections'
import { hrSettingsTextKeys } from '../../../../../modules/hr/settingsTabs'
import type { TenantIdentity } from '../../../../../modules/registry'
import { usePayrollConflict } from '../../../../../composables/usePayrollConflict'

const filename = resolve(import.meta.dirname, '../index.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor

function stubComponent(name: string) {
  return Vue.defineComponent({
    name,
    inheritAttrs: false,
    setup(_, { attrs, slots }) {
      return () => Vue.h('div', { 'data-stub': name, ...attrs }, slots.default?.())
    },
  })
}

async function renderHrSettings(options: { visibleParts: string[]; activeTab?: string; hash?: string; me?: TenantIdentity; capabilities?: string[] }) {
  const settingsPage = settingsPages().find(page => page.id === 'hr')!
  const visibleParts = settingsPage.parts.filter(part => options.visibleParts.includes(part.id))
  const groups = visibleSettingsGroups(settingsPage.groups, visibleParts.map(part => part.id))
  const activeTab = settingsActiveGroup(groups, options.hash ?? '', options.activeTab)
  const tabItems = groups.length < 2
    ? []
    : groups.map(group => ({
        key: `settings-tab-${group.id}`,
        label: group.labelKey,
        to: { query: { tab: group.id }, hash: '' },
        active: group.id === activeTab,
      }))
  const shows = (id: string) => visibleParts.some(part => part.id === id)
  const inTab = (partId: string) => {
    const group = groups.find(candidate => candidate.parts.includes(partId))
    return !group || group.id === activeTab
  }

  const query = (data: unknown) => ({ data: Vue.ref(data), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: vi.fn() })
  const script = compileScript(descriptor, { id: 'hr-settings-domain-test', inlineTemplate: false })
  const compiledTemplate = compileTemplate({
    id: 'hr-settings-domain-test',
    filename,
    source: descriptor.template!.content,
    compilerOptions: { mode: 'function', bindingMetadata: script.bindings, expressionPlugins: ['typescript'] },
  })
  const scriptCode = script.content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  const templateCode = compiledTemplate.code

  const bindings = {
    useVisitedSettingsParts,
    _defineComponent: Vue.defineComponent,
    ref: Vue.ref,
    computed: Vue.computed,
    WorkWeekForm: stubComponent('WorkWeekForm'),
    useHrWorkSchedule: () => query({ default_schedule: null, choices: [], other_schedule_employee_count: 0 }),
    LeaveSettingsForm: stubComponent('LeaveSettingsForm'),
    LeaveApprovalCard: stubComponent('LeaveApprovalCard'),
    ShiftSettingsForm: stubComponent('ShiftSettingsForm'),
    WarningSettingsForm: stubComponent('WarningSettingsForm'),
    WarningTypesCard: stubComponent('WarningTypesCard'),
    ExpenseSettingsForm: stubComponent('ExpenseSettingsForm'),
    ExpenseCategoriesCard: stubComponent('ExpenseCategoriesCard'),
    ExpenseFinanceSettingsForm: stubComponent('ExpenseFinanceSettingsForm'),
    InsuranceSettingsForm: stubComponent('InsuranceSettingsForm'),
    InsuranceProvidersCard: stubComponent('InsuranceProvidersCard'),
    EosCaseMapTable: stubComponent('EosCaseMapTable'),
    PayrollCostCenterTable: stubComponent('PayrollCostCenterTable'),
    PayrollFinanceSettingsForm: stubComponent('PayrollFinanceSettingsForm'),
    BankProfileForm: stubComponent('BankProfileForm'),
    BranchStrictCard: stubComponent('BranchStrictCard'),
    GosiRateTable: stubComponent('GosiRateTable'),
    PayrollGeneralSettingsForm: stubComponent('PayrollGeneralSettingsForm'),
    useI18n: () => ({ t: (key: string) => key }),
    useRoute: () => ({ query: {}, hash: options.hash ?? '' }),
    useMe: () => ({ me: Vue.ref(options.me ?? null) }),
    hrSettingsTextKeys,
    useHydrated: () => Vue.ref(true),
    useAccess: () => ({ can: (capability: string) => !options.capabilities || options.capabilities.includes(capability) }),
    useSettingsDomain: () => ({
      title: Vue.ref('settings.domains.hr.title'),
      description: Vue.ref('settings.domains.hr.description'),
      icon: Vue.ref('i-lucide-id-card'),
      tint: Vue.ref('coral'),
    }),
    useSettingsPage: () => ({
      parts: Vue.ref(visibleParts),
      activeTab: Vue.ref(activeTab),
      tabItems: Vue.ref(tabItems),
      inTab,
      shows,
    }),
    useHrLeaveSettings: () => query({ revision: 1 }),
    useHrLeaveApprovalProcess: () => query({ process: null, can_manage: true, href: null }),
    useHrShiftSettings: () => query({ revision: 1 }),
    useHrWarningSettings: () => query({ revision: 1 }),
    useHrWarningTypes: () => query({ items: [], total: 0 }),
    useHrExpenseSettings: () => query({ revision: 1 }),
    useHrExpenseCategories: () => query({ items: [], total: 0 }),
    useOperationProcesses: () => query({ items: [], total: 0 }),
    useHrExpenseFinanceSettings: () => query({ revision: 1 }),
    useHrInsuranceSettings: () => query({ revision: 1 }),
    useHrInsuranceProviders: () => query({ items: [], total: 0 }),
    useHrPayrollSettings: () => query({ revision: 1 }),
    useHrPayrollStructures: () => query({ items: [], total: 0 }),
    useHrGosiRates: () => query({ items: [], total: 0 }),
    useHrBankProfiles: () => query({ items: [], total: 0 }),
    useHrLeaveTypes: () => query({ items: [], total: 0 }),
    useHrPayrollFinanceSettings: () => query({ revision: 1 }),
    useHrPayrollFinanceLookups: () => ({ accounts: query({ items: [] }), journals: query({ items: [] }), analyticAccounts: query({ items: [] }) }),
    useHrPayrollCostCenters: () => query({ items: [], total: 0 }),
    useSetHrPayrollCostCenter: () => ({ mutateAsync: vi.fn() }),
    useSaveHrEosCase: () => ({ mutateAsync: vi.fn() }),
    useHrEosCases: () => query({ items: [], total: 0 }),
    ApiError: Error,
    isTruncated: () => false,
    saveErrorMessage: String,
    usePayrollConflict,
    isPayrollConflict: () => false,
  }
  const js = ts.transpileModule(scriptCode, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  const component = new Function(...Object.keys(bindings), js)(...Object.values(bindings))
  component.render = new Function('Vue', templateCode)(Vue)

  const app = Vue.createSSRApp(component)
  for (const name of [
    'SharedSettingsPage',
    'SharedPageHeader',
    'SharedForbiddenState',
    'SharedPageState',
    'SharedRecordSection',
    'SharedSettingsNavList',
    'SharedSettingsNavRow',
    'UAlert',
    'UButton',
  ]) {
    app.component(name, stubComponent(name))
  }
  app.component('SharedRouteTabs', Vue.defineComponent({
    name: 'SharedRouteTabs',
    props: ['items', 'ariaLabel'],
    setup(props) {
      return () => Vue.h('nav', { 'data-stub': 'SharedRouteTabs', 'aria-label': props.ariaLabel })
    },
  }))
  return renderToString(app)
}

describe('HR settings domain (Domain #8)', () => {
  it('opens each accounting mapping to the grant its server route accepts', async () => {
    const canEdit = (html: string, form: string) => html.match(new RegExp(`<div[^>]+data-stub="${form}"[^>]*>`))?.[0].includes('can-edit="true"')
    const expenses = (capabilities: string[]) => renderHrSettings({ visibleParts: ['expenses'], capabilities })
    const payroll = (capabilities: string[]) => renderHrSettings({ visibleParts: ['payroll'], capabilities: ['hr.payroll.read', ...capabilities] })

    expect(canEdit(await expenses(['hr.expenses.config']), 'ExpenseFinanceSettingsForm')).toBe(true)
    expect(canEdit(await expenses(['finance.setup.manage']), 'ExpenseFinanceSettingsForm')).toBe(false)
    expect(canEdit(await payroll(['hr.payroll.finance.manage']), 'PayrollFinanceSettingsForm')).toBe(true)
    expect(canEdit(await payroll(['finance.setup.manage']), 'PayrollFinanceSettingsForm')).toBe(true)
    expect(canEdit(await payroll([]), 'PayrollFinanceSettingsForm')).toBe(false)
  })

  it('declares three calm tabs ending with settings while preserving all nine part definitions', () => {
    const settings = hrManifest.settings!
    expect(settings.domain).toBe('hr')
    expect(settings.tint).toBe('coral')
    expect(settings.groups).toEqual([
      { id: 'leave', labelKey: 'settings.domains.hr.tabs.leave', parts: ['work-week', 'leave', 'shifts'] },
      { id: 'payroll', labelKey: 'settings.domains.hr.tabs.payroll', parts: ['payroll', 'insurance', 'expenses'] },
      { id: 'settings', labelKey: 'settings.domains.hr.tabs.settings', parts: ['warnings', 'branch-access', 'audit'] },
    ])
    expect(settings.parts.map(part => [part.id, part.capability, part.to, part.feature])).toEqual([
      ['work-week', 'hr.employees.manage', undefined, undefined],
      ['leave', 'hr.leave.config', undefined, 'hr.leave'],
      ['payroll', 'hr.payroll.read', undefined, undefined],
      ['audit', 'hr.payroll.audit.read', '/settings/apps/hr/audit', undefined],
      ['shifts', 'hr.shifts.manage', undefined, undefined],
      ['warnings', 'hr.warnings.manage', undefined, undefined],
      ['insurance', 'hr.insurance.manage', undefined, undefined],
      ['expenses', 'hr.expenses.config', undefined, 'hr.expenses'],
      ['branch-access', 'hr.employees.manage', undefined, undefined],
    ])
    const page = settingsPages().find(candidate => candidate.id === 'hr')!
    const auditPart = page.parts.find(part => part.id === 'audit')!
    expect(settingsPartPath(page, auditPart)).toBe('/settings/apps/hr/audit')
    expect(settingsActiveGroup(settings.groups!, '#audit', undefined)).toBe('settings')
    expect(visibleSettingsGroups(settings.groups, ['audit'])).toEqual([
      { id: 'settings', labelKey: 'settings.domains.hr.tabs.settings', parts: ['audit'] },
    ])
  })

  it('mounts only the selected settings group with its branch strictness card and calm audit link', async () => {
    const html = await renderHrSettings({
      visibleParts: ['leave', 'shifts', 'payroll', 'insurance', 'expenses', 'warnings', 'branch-access', 'audit'],
      activeTab: 'settings',
    })
    expect(html).toContain('title="settings.domains.hr.title"')
    expect(html).toContain('description="settings.domains.hr.description"')
    expect(html).toContain('aria-label="hr.settingsGroups.label"')
    for (const id of ['warnings', 'branch-access', 'audit']) {
      expect(html).toContain(`id="${id}"`)
    }
    expect(html).not.toContain('scope="payroll"')
    expect(html).toContain('scope="hr"')
    expect(html).toContain('test-id="hr-settings-audit-link"')
    expect(html).toContain('to="/settings/apps/hr/audit"')
    expect(html).toContain('icon="i-lucide-history"')
    expect(html).toContain('tint="coral"')
    expect(html).toContain('test-id="hr-payroll-sections-nav"')
  })

  it('omits the audit section and payroll jump card when the reader lacks those capabilities', async () => {
    const html = await renderHrSettings({
      visibleParts: ['leave', 'payroll'],
      activeTab: 'payroll',
    })
    expect(html).toContain('id="payroll"')
    expect(html).not.toContain('id="leave"')
    expect(html).not.toContain('id="audit"')
    expect(html).not.toContain('hr-settings-audit-link')
    expect(html).not.toContain('hr-payroll-sections-nav')
  })

  it('shows the full header description only with all four named modules, and the neutral description otherwise', async () => {
    const allFour = ['hr.leave', 'hr.shifts', 'hr.payroll', 'hr.insurance'] as const
    const tenant = (features: readonly string[]): TenantIdentity => ({
      platform: { readable_features: ['hr.enabled', ...features], writable_features: ['hr.enabled', ...features] },
    })

    const fullHtml = await renderHrSettings({ visibleParts: ['branch-access'], me: tenant(allFour) })
    expect(fullHtml).toContain('description="settings.domains.hr.description"')

    for (const missing of allFour) {
      const partialHtml = await renderHrSettings({
        visibleParts: ['branch-access'],
        me: tenant(allFour.filter(feature => feature !== missing)),
      })
      expect(partialHtml, `missing ${missing}`).toContain('description="settings.domains.hr.descriptionNeutral"')
    }

    const baseOnlyHtml = await renderHrSettings({ visibleParts: ['branch-access'], me: tenant([]) })
    expect(baseOnlyHtml).toContain('description="settings.domains.hr.descriptionNeutral"')
  })
})
