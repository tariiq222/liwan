import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { HrCompensationWriteSchema } from '@liwan/contracts'
import { ApiError } from '../../../composables/useApi'
import { usePayrollConflict } from '../../../composables/usePayrollConflict'
import { saveErrorMessage } from '../../../utils/formFeedback'
import { parseMoneyInput } from '../../../utils/moneyInput'
import { payrollFieldError } from '../../../utils/payrollErrors'

// Runs the form's real <script setup> without the DOM (the same harness idea as employee-general-form.test.ts).
const filename = resolve(import.meta.dirname, '../payroll/CompensationForm.vue')
const record = {
  employee: { id: 3, name: 'ليلى' }, basic_wage: 8000, housing_allowance: 2000, transport_allowance: 500, other_allowance: 0,
  fixed_wage: 10500, iban: 'SA0380000000608010167519', bank: { id: 4, name: 'بنك' }, gosi_number: null, gosi_registration_date: null, nationality: null, relationship_type: 'employee', statutory_benefits_apply: true, revision: 4,
}

const asked: unknown[] = []

function load(props: { employeeId: number; compensation: typeof record | null }) {
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = compileScript(descriptor, { id: 'compensation-form' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const code = ts.transpileModule(script, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  const reloadCompensation = vi.fn(async (): Promise<typeof record | null> => record)
  const reactiveProps = Vue.reactive({ ...props, reloadCompensation })
  const save = vi.fn(async (body: { revision: number }) => ({ ...record, ...body, revision: body.revision + 1 }))
  const emit = vi.fn()
  const bindings = {
    _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, nextTick: Vue.nextTick,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true), useToast: () => ({ add: vi.fn() }),
    useSaveHrCompensation: () => ({ mutateAsync: save, isPending: Vue.ref(false) }),
    usePayrollRelationshipItems: () => Vue.computed(() => []),
    refDebounced: (value: unknown) => value,
    useHrPayrollBanks: (search: unknown) => { asked.push(search); return { data: Vue.ref({ items: [{ id: 4, name: 'بنك', bic: null }, { id: 5, name: 'مصرف', bic: 'RJHISARI' }], total: 2 }), isFetching: Vue.ref(false) } },
    HrCompensationWriteSchema, ApiError, saveErrorMessage, parseMoneyInput, payrollFieldError, usePayrollConflict,
    focusFormField: vi.fn(),
  }
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const state = component.setup(reactiveProps, { expose: () => {}, emit })
  return { state, save, emit, props: reactiveProps, reloadCompensation }
}

describe('CompensationForm amounts', () => {
  it('submits numeric amounts whether a field holds text or a number', async () => {
    const { state, save, emit } = load({ employeeId: 3, compensation: record })
    state.basicWage.value = 8500 // a numeric input emits a number after the first keystroke
    state.housingAllowance.value = '2500'
    await state.submit()
    expect(save).toHaveBeenCalledWith({
      basic_wage: 8500, housing_allowance: 2500, transport_allowance: 500, other_allowance: 0,
      iban: 'SA0380000000608010167519', bank_id: 4, gosi_number: null, gosi_registration_date: null, relationship_type: 'employee', statutory_benefits_apply: true, revision: 4,
    })
    expect(emit).toHaveBeenCalledWith('saved', expect.anything())
  })

  it('submits the bank the customer picked, and null when none is on record', async () => {
    const { state, save } = load({ employeeId: 3, compensation: record })
    state.bankId.value = 5
    await state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ bank_id: 5 }))
    const empty = load({ employeeId: 4, compensation: null })
    empty.state.basicWage.value = '1000'
    await empty.state.submit()
    expect(empty.save).toHaveBeenCalledWith(expect.objectContaining({ bank_id: null }))
  })

  it('hands the typed bank search to the server query instead of filtering one page locally', () => {
    asked.length = 0
    const { state } = load({ employeeId: 3, compensation: record })
    state.bankSearch.value = 'RJHI'
    expect(asked).toHaveLength(1)
    expect((asked[0] as { value: string }).value).toBe('RJHI')
  })

  it('offers the bank on record even when the catalog does not list it', () => {
    const { state } = load({ employeeId: 3, compensation: { ...record, bank: { id: 99, name: 'بنك قديم' } } })
    expect(state.bankItems.value[0]).toEqual({ value: 99, label: 'بنك قديم' })
  })

  it('submits the relationship the customer chose, whatever it is', async () => {
    const { state, save } = load({ employeeId: 3, compensation: record })
    state.relationshipType.value = 'consultant'
    await state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ relationship_type: 'consultant' }))
  })

  it('moves the switch to the new type\'s default and says so, and the customer may override it', async () => {
    const { state, save } = load({ employeeId: 3, compensation: record })
    expect(state.switchReset.value).toBe(false)
    state.changeRelationship('independent_contractor')
    expect(state.statutoryBenefits.value).toBe(false)
    expect(state.switchReset.value).toBe(true)
    await state.submit()
    expect(save).toHaveBeenLastCalledWith(expect.objectContaining({ relationship_type: 'independent_contractor', statutory_benefits_apply: false }))
    state.statutoryBenefits.value = true
    await state.submit()
    expect(save).toHaveBeenLastCalledWith(expect.objectContaining({ relationship_type: 'independent_contractor', statutory_benefits_apply: true }))
    state.changeRelationship('employee')
    expect(state.statutoryBenefits.value).toBe(true)
  })

  it('loads the stored switch of a contractor and keeps it when the type is picked again', () => {
    const stored = { ...record, relationship_type: 'consultant', statutory_benefits_apply: true }
    const { state } = load({ employeeId: 3, compensation: stored })
    expect(state.statutoryBenefits.value).toBe(true)
    expect(state.switchReset.value).toBe(false)
    state.changeRelationship('consultant')
    expect(state.statutoryBenefits.value).toBe(true)
    expect(state.switchReset.value).toBe(false)
  })

  it('defaults the switch by type for a first-time record', () => {
    expect(load({ employeeId: 4, compensation: null }).state.statutoryBenefits.value).toBe(true)
  })

  it('reads Arabic-Indic digits and the Arabic decimal mark', async () => {
    const { state, save } = load({ employeeId: 3, compensation: record })
    state.basicWage.value = '٨٥٠٠٫٥٠'
    await state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ basic_wage: 8500.5 }))
  })

  it('refuses an empty basic wage without calling the server', async () => {
    const { state, save } = load({ employeeId: 3, compensation: record })
    state.basicWage.value = ''
    await state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(state.summaryErrors.value.map((item: { field: string }) => item.field)).toEqual(['basic_wage'])
  })

  it('keeps unsaved edits on a refetch and reseeds a clean form', async () => {
    const { state, props } = load({ employeeId: 3, compensation: record })
    state.basicWage.value = 9000
    props.compensation = { ...record, basic_wage: 8100 }
    await Vue.nextTick()
    expect(state.basicWage.value).toBe(9000)
    state.basicWage.value = '8000' // back to the seeded text: the form is clean again
    props.compensation = { ...record, basic_wage: 8200 }
    await Vue.nextTick()
    expect(state.basicWage.value).toBe('8200')
  })
})

describe('CompensationForm revision conflicts', () => {
  const stale = () => new ApiError(409, 'conflict', 'changed; reload before saving')

  it('sends the revision the form was seeded from, not a newer one from the cache', async () => {
    const { state, save, props } = load({ employeeId: 3, compensation: record })
    state.basicWage.value = '9000'
    props.compensation = { ...record, iban: 'SA4420000001234567891234', revision: 5 }
    await Vue.nextTick()
    await state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ basic_wage: 9000, iban: record.iban, revision: 4 }))
  })

  it('a clean form follows a refetch with its revision', async () => {
    const { state, save, props } = load({ employeeId: 3, compensation: record })
    props.compensation = { ...record, basic_wage: 8200, revision: 5 }
    await Vue.nextTick()
    await state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ basic_wage: 8200, revision: 5 }))
  })

  it('a first save sends 0 and the next one the revision of the answer', async () => {
    const { state, save } = load({ employeeId: 4, compensation: null })
    state.basicWage.value = '1000'
    await state.submit()
    expect(save).toHaveBeenLastCalledWith(expect.objectContaining({ revision: 0 }))
    state.basicWage.value = '1100'
    await state.submit()
    expect(save).toHaveBeenLastCalledWith(expect.objectContaining({ basic_wage: 1100, revision: 1 }))
  })

  it('a conflict keeps what was typed and blocks saving until the user reloads', async () => {
    const { state, save, emit, reloadCompensation } = load({ employeeId: 3, compensation: record })
    save.mockRejectedValueOnce(stale())
    state.basicWage.value = '9000'
    await state.submit()
    expect([state.conflict.value, state.errorMessage.value, state.basicWage.value]).toEqual([true, 'hrPayroll.compensation.conflict', '9000'])
    await state.submit()
    expect(save).toHaveBeenCalledTimes(1)
    expect(emit).not.toHaveBeenCalled()
    reloadCompensation.mockRejectedValueOnce(new Error('offline'))
    await state.reload()
    expect([state.conflict.value, Boolean(state.reloadFailure.value), state.basicWage.value]).toEqual([true, true, '9000'])
    reloadCompensation.mockResolvedValueOnce({ ...record, basic_wage: 8300, revision: 6 })
    await state.reload()
    expect([state.conflict.value, state.basicWage.value, state.dirty.value]).toEqual([false, '8300', false])
    state.basicWage.value = '9000'
    await state.submit()
    expect(save).toHaveBeenLastCalledWith(expect.objectContaining({ basic_wage: 9000, revision: 6 }))
  })
})
