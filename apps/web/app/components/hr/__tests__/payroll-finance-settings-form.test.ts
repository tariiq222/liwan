import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { HR_PAYROLL_ACCOUNT_ROLES, HR_PAYROLL_ENTRY_DETAILS } from '@liwan/contracts'
import { DEFAULT_STUBS, fakeT } from '@liwan/ui/test/helpers/renderShared'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { useLoadFinanceSections } from '../../../composables/finance/useFinanceSettings'
import { useTenantSections } from '../../../composables/useTenantSections'
import { NO_RECORD, accountChoicesFor, payrollFinanceDraft, payrollFinancePatch, withCurrent } from '../../../utils/payrollFinanceSettings'
import { payrollFieldError } from '../../../utils/payrollErrors'

// The default cost center is offered only while the analytic section of Finance is on: with it off the server answers
// 403 `module_disabled` to the field, so the form hides it. The switch comes from the tenant sections the finance
// middleware publishes (`useTenantSections`); a section nobody published is open. Rendered test, as the general form's.
const filename = resolve(import.meta.dirname, '../payroll/PayrollFinanceSettingsForm.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const code = ts.transpileModule(compileScript(descriptor, { id: 'payroll-finance-settings', inlineTemplate: true }).content, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
}).outputText

const ACCOUNTS = Object.fromEntries(HR_PAYROLL_ACCOUNT_ROLES.map(role => [role, null]))
const SETTINGS = { journal: null, accounts: ACCOUNTS, default_analytic_account: null, entry_detail: 'aggregated' }

const MODULES: Record<string, unknown> = {
  'vue': Vue,
  '@liwan/contracts': { HR_PAYROLL_ACCOUNT_ROLES, HR_PAYROLL_ENTRY_DETAILS },
  '@/composables/settings/useSettingsForm': { useSettingsForm },
  '@/utils/payrollFinanceSettings': { NO_RECORD, accountChoicesFor, payrollFinanceDraft, payrollFinancePatch, withCurrent },
  '@/utils/payrollErrors': { payrollFieldError },
}

function load(sections: () => { readonly value: Readonly<Record<string, boolean>> }) {
  const require = (specifier: string) => {
    if (specifier in MODULES) return MODULES[specifier]
    throw new Error(`PayrollFinanceSettingsForm.vue imports ${specifier}; declare it in MODULES`)
  }
  const globals = {
    ref: Vue.ref, computed: Vue.computed, watch: Vue.watch,
    useI18n: () => ({ t: fakeT() }), useHydrated: () => Vue.ref(true),
    useTenantSections: sections,
    usePatchHrPayrollFinanceSettings: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
  }
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', ...Object.keys(globals), code)(require, exports, ...Object.values(globals))
  return exports.default!
}

const control = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs }) { return () => Vue.h(tag, { 'data-testid': attrs['data-testid'] }) },
})
const card = Vue.defineComponent({ inheritAttrs: false, setup(_, { slots }) { return () => Vue.h('section', slots.default?.()) } })
const passthrough = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.default?.()) } })

async function render(sections: () => { readonly value: Readonly<Record<string, boolean>> }) {
  const props = { settings: SETTINGS, canEdit: true, journals: [], accounts: [], analyticAccounts: [], truncated: false, reloadSettings: vi.fn() }
  const app = Vue.createSSRApp({ render: () => Vue.h(load(sections), props) })
  app.config.globalProperties.$t = fakeT() as never
  for (const [tag, stub] of Object.entries({
    ...DEFAULT_STUBS, SharedSettingsCard: card, UFormField: passthrough, UAlert: control('div'),
    USelect: control('select'), UInput: control('input'),
  })) app.component(tag, stub)
  return renderToString(app)
}

beforeEach(() => { vi.stubGlobal('useI18n', () => ({ t: fakeT() })) })
afterEach(() => { vi.unstubAllGlobals() })

describe('PayrollFinanceSettingsForm follows the analytic section', () => {
  it('offers the default cost center while the section is on or nobody published it', async () => {
    for (const sections of [{} as Record<string, boolean>, { 'finance.analytic': true }]) {
      expect(await render(() => Vue.ref(sections))).toContain('data-testid="hr-payroll-finance-analytic"')
    }
  })

  it('hides the default cost center for a payroll manager without Finance access when analytic is off', async () => {
    const me = {
      id: 9, company: { id: 3 }, capabilities: ['hr.payroll.read', 'hr.payroll.finance.manage'],
      entitlements: { 'finance.enabled': true, 'hr.enabled': true, 'hr.payroll': true },
    }
    const state = Vue.ref(null)
    vi.stubGlobal('useNuxtData', () => ({ data: Vue.ref(me) }))
    vi.stubGlobal('useState', () => state)
    vi.stubGlobal('useRequestFetch', () => vi.fn().mockResolvedValue({
      modules: { assets: true, budgets: true, analytic: false, multi_currency: true, recurring: false, cheques: false, approvals: false },
    }))
    await useLoadFinanceSections()(me)
    const html = await render(useTenantSections)
    expect(html).not.toContain('data-testid="hr-payroll-finance-analytic"')
    expect(html).toContain('data-testid="hr-payroll-finance-journal"')
    expect(html).toContain('data-testid="hr-payroll-finance-detail"')
  })
})
