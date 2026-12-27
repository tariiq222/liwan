import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import * as contracts from '@liwan/contracts'
import type { HrEosCase, HrSettlement } from '@liwan/contracts'
import { parseMoneyInput } from '../../../utils/moneyInput'

// Runs the section's real <script setup> without the DOM. The `case` model is the page's: a ref the test reads and sets.
const filename = resolve(import.meta.dirname, '../payroll/EosSettlementSection.vue')
const draft = {
  id: 7, employee: { id: 2, name: 'خالد' }, departure_date: '2026-11-30', departure_mismatch: false, case: 'resignation',
  service_years: 3, eos_wage: 10500, award: 5250, leave_days: 12.5, leave_amount: 4375, open_deductions: 300, total: 9325,
  currency: 'SAR', state: 'draft', can_confirm: true, revision: 2,
} as HrSettlement

function load(settlement: HrSettlement | null, chosen: HrEosCase | null = settlement?.case ?? null) {
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = compileScript(descriptor, { id: 'eos-settlement-section' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const code = ts.transpileModule(script, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  const props = Vue.reactive({
    settlement, estimate: null, canManage: true, saving: false, confirming: false, error: '', conflict: false, reloading: false, reloadFailed: false,
  })
  const model = Vue.ref(chosen)
  const emit = vi.fn()
  const bindings = {
    _defineComponent: Vue.defineComponent, _mergeModels: (own: object, model: object) => ({ ...own, ...model }), _useModel: () => model,
    computed: Vue.computed, ref: Vue.ref, watch: Vue.watch,
    useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('ar') }), useHydrated: () => Vue.ref(true),
    HR_EOS_CASES: contracts.HR_EOS_CASES, HrEosCaseSchema: contracts.HrEosCaseSchema, HrSettlementWriteSchema: contracts.HrSettlementWriteSchema,
    parseMoneyInput, formatPayrollAmount: String, payrollCurrencyLabel: String, formatDate: String,
  }
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const state = component.setup(props, { expose: () => {}, emit })
  return { state, props, model, emit }
}

describe('EosSettlementSection revisions', () => {
  it('a first save sends 0 and the next one the revision of the answer', async () => {
    const { state, props, emit } = load(null, 'resignation')
    state.openDeductions.value = '300'
    state.save()
    expect(emit).toHaveBeenLastCalledWith('save', { case: 'resignation', open_deductions: 300, revision: 0 })
    props.settlement = { ...draft, revision: 1 }
    await Vue.nextTick()
    state.openDeductions.value = '400'
    state.save()
    expect(emit).toHaveBeenLastCalledWith('save', { case: 'resignation', open_deductions: 400, revision: 1 })
  })

  it('an edited form keeps its text and the revision it was filled from when the settlement changes behind it', async () => {
    const { state, props, model, emit } = load(draft)
    state.openDeductions.value = '450'
    state.pickCase('termination')
    props.settlement = { ...draft, open_deductions: 700, revision: 3 }
    await Vue.nextTick()
    expect([state.openDeductions.value, model.value]).toEqual(['450', 'termination'])
    state.save()
    expect(emit).toHaveBeenLastCalledWith('save', { case: 'termination', open_deductions: 450, revision: 2 })
  })

  it('an untouched form follows a newer settlement, its case included', async () => {
    const { state, props, model, emit } = load(draft)
    props.settlement = { ...draft, case: 'termination', open_deductions: 700, revision: 3 }
    await Vue.nextTick()
    expect([state.openDeductions.value, model.value]).toEqual(['700', 'termination'])
    state.save()
    expect(emit).toHaveBeenLastCalledWith('save', { case: 'termination', open_deductions: 700, revision: 3 })
  })

  it('a confirmation sends the revision shown when it was asked for, not one that arrived since', async () => {
    const { state, props, emit } = load(draft)
    state.askConfirm()
    props.settlement = { ...draft, open_deductions: 700, total: 8925, revision: 3 }
    await Vue.nextTick()
    state.confirmSettlement()
    expect(emit).toHaveBeenLastCalledWith('confirm', 2)
  })

  it('a conflict keeps what was typed and blocks both writes until the reload fills the form again', async () => {
    const { state, props, model, emit } = load(draft)
    state.openDeductions.value = '450'
    state.pickCase('termination')
    props.conflict = true
    props.settlement = { ...draft, open_deductions: 700, revision: 3 }
    await Vue.nextTick()
    state.save()
    state.askConfirm()
    state.confirmSettlement()
    expect(emit).not.toHaveBeenCalled()
    expect(state.openDeductions.value).toBe('450')
    props.conflict = false
    await Vue.nextTick()
    expect([state.openDeductions.value, model.value]).toEqual(['700', 'resignation'])
    state.save()
    expect(emit).toHaveBeenLastCalledWith('save', { case: 'resignation', open_deductions: 700, revision: 3 })
  })
})
