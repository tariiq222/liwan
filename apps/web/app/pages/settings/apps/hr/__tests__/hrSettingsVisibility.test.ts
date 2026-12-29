import { useHrPayrollSettings, useHrPayrollStructures, useHrGosiRates } from '../../../../../composables/useHrPayrollSettings'
import { useHrPayrollFinanceSettings } from '../../../../../composables/useHrPayrollFinance'
import { useHrEosCases } from '../../../../../composables/useHrPayrollEos'
import { hrPayrollKeys } from '../../../../../composables/useHrPayrollCompensation'
import { useVisitedSettingsParts } from '../../../../../composables/settings/useVisitedSettingsParts'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { QueryClient, VueQueryPlugin, useQuery } from '@tanstack/vue-query'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { hrSettingsTextKeys } from '../../../../../modules/hr/settingsTabs'
import { usePayrollConflict } from '../../../../../composables/usePayrollConflict'
import { settingsActiveGroup, visibleSettingsGroups } from '../../../../../composables/nav/settingsSections'
import hrManifest from '../../../../../modules/hr/manifest'

type HostNode = { type: string; children: HostNode[]; parent: HostNode | null; props: Record<string, unknown>; style: { display?: string }; text: string }
const node = (type = 'root', text = ''): HostNode => ({ type, text, children: [], parent: null, props: {}, style: {} })
const renderer = Vue.createRenderer<HostNode, HostNode>({
  patchProp: (el, key, _old, value) => { el.props[key] = value },
  insert(child, parent, anchor) {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    parent.children.splice(index < 0 ? parent.children.length : index, 0, child)
  },
  remove(child) { if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1); child.parent = null },
  createElement: type => node(type), createText: text => node('text', text), createComment: () => node('comment'),
  setText: (el, text) => { el.text = text }, setElementText: (el, text) => { el.text = text; el.children = [] },
  parentNode: el => el.parent, nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
})
const all = (root: HostNode): HostNode[] => [root, ...root.children.flatMap(all)]
const byId = (root: HostNode, id: string) => all(root).find(el => el.props.id === id)

const filename = resolve(import.meta.dirname, '../index.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const cleanups: (() => void)[] = []
afterEach(() => { cleanups.splice(0).forEach(cleanup => cleanup()); vi.unstubAllGlobals() })

const passthrough = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const editor = Vue.defineComponent({
  props: { settings: Object },
  setup() {
    const draft = Vue.ref('')
    return () => Vue.h('input', { 'data-testid': 'draft', value: draft.value, onInput: (value: string) => { draft.value = value } })
  },
})

function setupPage(tab = 'leave', hash = '', hydratedInitially = true) {
  const route = Vue.reactive({ query: { tab }, hash })
  const hydrated = Vue.ref(hydratedInitially)
  const parts = Vue.ref(hrManifest.settings!.parts.map(({ id }) => ({ id })))
  const groups = Vue.computed(() => visibleSettingsGroups(hrManifest.settings!.groups, parts.value.map(part => part.id)))
  const activeTab = Vue.computed(() => settingsActiveGroup(groups.value, hydrated.value ? route.hash : '', route.query.tab))
  const inTab = (id: string) => {
    const group = groups.value.find(item => item.parts.includes(id))
    return !group || group.id === activeTab.value
  }
  const requests: string[] = []
  const payrollAllowed = Vue.ref(true)
  const can = (capability: string) => capability !== 'hr.payroll.read' || payrollAllowed.value
  const requestNames: Record<string, string> = { settings: 'payroll', structures: 'structures', 'gosi-rates': 'rates', 'finance-settings': 'payroll-finance', 'eos-cases': 'eos-cases' }
  vi.stubGlobal('useAccess', () => ({ can }))
  vi.stubGlobal('useApi', () => ({ $api: async (path: string) => {
    requests.push(requestNames[path.split('/').at(-1)!] ?? path)
    return { revision: 1, items: [], total: 0 }
  } }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  const query = (name: string, enabled: Vue.MaybeRefOrGetter<boolean> = true) => useQuery({
    queryKey: [name],
    enabled: Vue.computed(() => Vue.toValue(enabled)),
    queryFn: async () => { requests.push(name); return { revision: 1, items: [], total: 0 } },
  })
  const script = compileScript(descriptor, { id: 'hr-settings-visibility' })
  const template = compileTemplate({ id: 'hr-settings-visibility', filename, source: descriptor.template!.content,
    compilerOptions: { mode: 'function', bindingMetadata: script.bindings, expressionPlugins: ['typescript'] } })
  const bindings = {
    useVisitedSettingsParts,
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed,
    useI18n: () => ({ t: String }), useRoute: () => route, useHydrated: () => hydrated,
    useAccess: () => ({ can }), useMe: () => ({ me: Vue.ref(null) }), hrSettingsTextKeys,
    useSettingsDomain: () => ({ title: Vue.ref('hr'), description: Vue.ref('hr'), icon: Vue.ref(''), tint: Vue.ref('coral') }),
    useSettingsPage: () => ({ parts, activeTab, tabItems: Vue.ref([]), inTab, shows: (id: string) => parts.value.some(part => part.id === id) }),
    WorkWeekForm: editor, LeaveSettingsForm: editor, LeaveApprovalCard: passthrough, ShiftSettingsForm: editor,
    WarningSettingsForm: editor, WarningTypesCard: passthrough, ExpenseSettingsForm: editor,
    ExpenseCategoriesCard: passthrough, ExpenseFinanceSettingsForm: passthrough, InsuranceSettingsForm: editor,
    InsuranceProvidersCard: passthrough, EosCaseMapTable: passthrough, PayrollCostCenterTable: passthrough,
    PayrollFinanceSettingsForm: passthrough, BankProfileForm: passthrough, GosiRateTable: passthrough, PayrollGeneralSettingsForm: editor,
    BranchStrictCard: Vue.defineComponent({ props: ['scope'], setup: props => { query(`branch-${props.scope}`); return () => Vue.h('div') } }),
    useHrLeaveSettings: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('leave', enabled),
    useHrLeaveApprovalProcess: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('leave-approval', enabled),
    useHrWorkSchedule: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('work-week', enabled),
    useHrShiftSettings: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('shifts', enabled),
    useHrWarningSettings: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('warnings', enabled),
    useHrWarningTypes: (_: string, enabled: Vue.MaybeRefOrGetter<boolean>) => query('warning-types', enabled),
    useHrExpenseSettings: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('expenses', enabled),
    useHrExpenseCategories: (_: string, enabled: Vue.MaybeRefOrGetter<boolean>) => query('expense-categories', enabled),
    useHrExpenseFinanceSettings: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('expense-finance', enabled),
    useOperationProcesses: (_: unknown, enabled: Vue.MaybeRefOrGetter<boolean>) => query('processes', enabled),
    useHrInsuranceSettings: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('insurance', enabled),
    useHrInsuranceProviders: (_: string, enabled: Vue.MaybeRefOrGetter<boolean>) => query('insurance-providers', enabled),
    useHrPayrollSettings,
    useHrPayrollStructures,
    useHrGosiRates,
    useHrBankProfiles: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('bank-profiles', enabled),
    useHrLeaveTypes: (options: { enabled: Vue.MaybeRefOrGetter<boolean> }) => query('leave-types', options.enabled),
    useHrPayrollFinanceSettings,
    useHrEosCases,
    useHrPayrollFinanceLookups: (options: { mapping: Vue.MaybeRefOrGetter<boolean>; analytic: Vue.MaybeRefOrGetter<boolean> }) => ({
      accounts: query('accounts', options.mapping), journals: query('journals', options.mapping), analyticAccounts: query('analytic-accounts', options.analytic),
    }),
    useHrPayrollCostCenters: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('cost-centers', enabled),
    useSetHrPayrollCostCenter: () => ({ mutateAsync: vi.fn() }), useSaveHrEosCase: () => ({ mutateAsync: vi.fn() }),
    ApiError: Error, isTruncated: () => false, saveErrorMessage: String, usePayrollConflict, isPayrollConflict: () => false,
  }
  const code = script.content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const js = ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  const component = new Function(...Object.keys(bindings), js)(...Object.values(bindings))
  component.render = new Function('Vue', template.code)(Vue)
  const app = renderer.createApp(component)
  app.use(VueQueryPlugin, { queryClient: client })
  for (const name of ['SharedSettingsPage', 'SharedPageHeader', 'SharedForbiddenState', 'SharedPageState', 'SharedRecordSection', 'SharedSettingsNavList', 'SharedSettingsNavRow', 'SharedRouteTabs', 'UAlert', 'UButton']) app.component(name, passthrough)
  const root = node()
  app.mount(root)
  cleanups.push(() => { app.unmount(); client.clear() })
  return { route, hydrated, parts, requests, client, root, payrollAllowed }

}

const settle = async () => { await Vue.nextTick(); await new Promise(resolve => setTimeout(resolve, 0)); await Vue.nextTick() }
describe('HR settings panel visibility', () => {
  it('keeps never-opened groups idle and preserves a mounted draft and invalidation after tab changes', async () => {
    const page = setupPage()
    await settle()
    expect(page.requests.sort()).toEqual(['leave', 'leave-approval', 'shifts', 'work-week'])
    expect(byId(page.root, 'payroll')).toBeUndefined()
    const leaveInput = all(byId(page.root, 'leave')!).find(el => el.type === 'input')!
    ;(leaveInput.props.onInput as (value: string) => void)('unsaved leave policy')
    page.route.query.tab = 'payroll'
    await settle()
    expect(page.requests).toContain('payroll')
    expect(page.requests).toContain('expenses')
    expect(page.requests).not.toContain('warnings')
    page.route.query.tab = 'leave'
    await settle()
    expect(all(byId(page.root, 'leave')!).find(el => el.type === 'input')).toBe(leaveInput)
    expect(leaveInput.props.value).toBe('unsaved leave policy')
    const before = page.requests.filter(name => name === 'payroll').length
    await page.client.invalidateQueries({ queryKey: hrPayrollKeys.settings })
    expect(page.requests.filter(name => name === 'payroll')).toHaveLength(before + 1)
    page.parts.value = page.parts.value.filter(part => part.id !== 'payroll')
    await settle()
    await page.client.invalidateQueries({ queryKey: hrPayrollKeys.settings })
    expect(page.requests.filter(name => name === 'payroll')).toHaveLength(before + 1)
  })

  it('keeps payroll reads disabled when the capability is absent, including after invalidation', async () => {
    const page = setupPage()
    page.payrollAllowed.value = false
    page.route.query.tab = 'payroll'
    await settle()
    expect(page.requests).not.toContain('payroll')
    expect(page.requests).not.toContain('structures')
    expect(page.requests).not.toContain('rates')
    expect(page.requests).not.toContain('payroll-finance')
    expect(page.requests).not.toContain('eos-cases')
    await page.client.invalidateQueries({ queryKey: hrPayrollKeys.settings })
    expect(page.requests).not.toContain('payroll')
  })

  it('honors a hydrated hash before the query tab, while the initial render follows the query', async () => {
    const page = setupPage('settings', '#expenses', false)
    await settle()
    expect(page.requests.sort()).toEqual(['branch-hr', 'warning-types', 'warnings'])
    page.hydrated.value = true
    await settle()
    expect(byId(page.root, 'expenses')!.style.display).not.toBe('none')
    expect(page.requests).toContain('expenses')
    expect(page.requests).not.toContain('leave')
    page.route.hash = ''
    await settle()
    expect(byId(page.root, 'warnings')!.style.display).not.toBe('none')
  })
})
