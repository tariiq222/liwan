import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { QueryClient, VueQueryPlugin, useQuery } from '@tanstack/vue-query'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useVisitedSettingsParts } from '../../../../../composables/settings/useVisitedSettingsParts'
import { settingsActiveGroup, visibleSettingsGroups } from '../../../../../composables/nav/settingsSections'
import financeManifest from '../../../../../modules/finance/manifest'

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

// The amount cards mount only once the setup read names the company currency.
const SETUP_READ = {
  ready: true, blockers: [],
  company: { name: 'company', currency: 'SAR', vat_registered: true },
  chart: { loaded: true }, journals: {}, taxes: {},
  zatca: { api_mode: 'sandbox', journals: [] },
}

function setupPage(tab = 'accounts', hash = '', hydratedInitially = true) {
  const route = Vue.reactive({ query: { tab }, hash })
  const hydrated = Vue.ref(hydratedInitially)
  const parts = Vue.ref(financeManifest.settings!.parts.map(({ id }) => ({ id })))
  const groups = Vue.computed(() => visibleSettingsGroups(financeManifest.settings!.groups, parts.value.map(part => part.id)))
  const activeTab = Vue.computed(() => settingsActiveGroup(groups.value, hydrated.value ? route.hash : '', route.query.tab))
  const inTab = (id: string) => {
    const group = groups.value.find(item => item.parts.includes(id))
    return !group || group.id === activeTab.value
  }
  const requests: string[] = []
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  const query = (name: string, enabled: Vue.MaybeRefOrGetter<boolean> = true, data: unknown = {}) => useQuery({
    queryKey: [name],
    enabled: Vue.computed(() => Vue.toValue(enabled)),
    queryFn: async () => { requests.push(name); return data },
  })
  // A section card that reads its own data when it mounts.
  const reader = (name: string) => Vue.defineComponent({ setup: () => { query(name); return () => Vue.h('div') } })
  const approvalDraft = Vue.defineComponent({
    setup() {
      query('approval-card')
      const draft = Vue.ref('')
      return () => Vue.h('input', { value: draft.value, onInput: (value: string) => { draft.value = value } })
    },
  })

  const script = compileScript(descriptor, { id: 'finance-settings-visibility' })
  const template = compileTemplate({ id: 'finance-settings-visibility', filename, source: descriptor.template!.content,
    compilerOptions: { mode: 'function', bindingMetadata: script.bindings, expressionPlugins: ['typescript'] } })
  const bindings = {
    useVisitedSettingsParts,
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed, watch: Vue.watch,
    useI18n: () => ({ t: String }), useRoute: () => route, useRouter: () => ({ replace: vi.fn() }), useHydrated: () => hydrated,
    useAccess: () => ({ can: () => true }),
    useSettingsDomain: () => ({ title: Vue.ref('finance'), description: Vue.ref('finance'), icon: Vue.ref('') }),
    useSettingsPage: () => ({ parts, groups, activeTab, tabItems: Vue.ref([]), inTab, shows: (id: string) => parts.value.some(part => part.id === id) }),
    // The header and the accounts tab's fiscal card read these two, so they are page reads.
    useFinanceSetup: () => ({ ...query('setup', true, SETUP_READ), scope: Vue.ref(null) }),
    useFinanceSettings: () => query('settings', true, { can_manage: true, modules: { multi_currency: true } }),
    useFinancePresets: (enabled: Vue.MaybeRefOrGetter<boolean>) => query('presets', enabled, { items: [] }),
    financeSetupProgress: () => null, financeSetupScopeToken: String, ZATCA_JOURNAL_TONE: {},
    AnalyticPlansSection: reader('analytic-plans'), AnalyticAccountsSection: reader('analytic-accounts'),
    ZatcaView: reader('zatca'), ClosingView: reader('closing'), AuditPreview: reader('audit'),
    FinanceApprovalPolicyCard: approvalDraft, FinanceCreditLimitCard: reader('credit-limits'),
    FinanceModulesCard: reader('modules'), BranchStrictCard: reader('branch-strictness'),
    SettingsPreviewCard: passthrough, SetupChecklist: passthrough, FiscalSetupCard: passthrough, FiscalHardLockCard: passthrough,
    FinancePresetsCard: passthrough, FinanceCurrencyCard: passthrough, FinanceVendorWithholdingCard: passthrough,
    FinanceBankImportCard: passthrough, FinanceBankReconcileCard: passthrough, FinanceLockedPeriodCard: passthrough,
    FinanceChequesSettingsCard: passthrough, FinancePaymentRemindersCard: passthrough,
  }
  const code = script.content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const js = ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  const component = new Function(...Object.keys(bindings), js)(...Object.values(bindings))
  component.render = new Function('Vue', template.code)(Vue)
  const app = renderer.createApp(component)
  app.use(VueQueryPlugin, { queryClient: client })
  for (const name of ['SharedSettingsPage', 'SharedPageHeader', 'SharedForbiddenState', 'SharedPageState', 'SharedRecordSection', 'SharedPropertiesPanel', 'SharedPropertyRow', 'SharedStatusBadge', 'SharedSettingsNavList', 'SharedSettingsNavRow', 'SharedRouteTabs', 'UAlert']) app.component(name, passthrough)
  const root = node()
  app.mount(root)
  cleanups.push(() => { app.unmount(); client.clear() })
  return { route, hydrated, requests, root }
}

const settle = async () => { await Vue.nextTick(); await new Promise(resolve => setTimeout(resolve, 0)); await Vue.nextTick() }
const ACCOUNTS_READS = ['analytic-accounts', 'analytic-plans', 'settings', 'setup']
const COMPLIANCE_READS = ['approval-card', 'audit', 'closing', 'credit-limits', 'zatca']
const SETTINGS_READS = ['branch-strictness', 'modules', 'presets']

describe('finance settings panel visibility', () => {
  it('reads each tab once on its first visit and keeps its drafts afterwards', async () => {
    const page = setupPage()
    await settle()
    expect(page.requests.sort()).toEqual(ACCOUNTS_READS)
    expect(byId(page.root, 'zatca')).toBeUndefined()

    page.route.query.tab = 'compliance'
    await settle()
    expect(page.requests.sort()).toEqual([...ACCOUNTS_READS, ...COMPLIANCE_READS].sort())
    const compliance = () => all(page.root).find(el => el.props['data-testid'] === 'finance-compliance-policies')!
    const input = all(compliance()).find(el => el.type === 'input')!
    ;(input.props.onInput as (value: string) => void)('unsaved approval policy')

    page.route.query.tab = 'settings'
    await settle()
    page.route.query.tab = 'compliance'
    await settle()
    expect(page.requests.sort()).toEqual([...ACCOUNTS_READS, ...COMPLIANCE_READS, ...SETTINGS_READS].sort())
    expect(all(compliance()).find(el => el.type === 'input')).toBe(input)
    expect(input.props.value).toBe('unsaved approval policy')
  })

  it.each([
    { tab: 'compliance', hash: '#zatca', anchor: 'zatca' },
    { tab: 'accounts', hash: '#cheques', anchor: 'approvals' },
  ])('mounts the sections of the deep link ?tab=$tab$hash once hydrated', async ({ tab, hash, anchor }) => {
    const page = setupPage(tab, hash, false)
    await settle()
    page.hydrated.value = true
    await settle()
    expect(page.requests).toEqual(expect.arrayContaining(COMPLIANCE_READS))
    const card = anchor === 'zatca' ? byId(page.root, 'zatca') : all(page.root).find(el => el.props['data-testid'] === 'finance-compliance-policies')
    expect(card?.style.display).not.toBe('none')
    expect(card).toBeDefined()
  })
})
