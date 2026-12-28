import { resolve } from 'node:path'
import { readFileSync } from 'node:fs'
import { compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import * as Vue from 'vue'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { setupSfc, mutation } from '../../../components/access/__tests__/sfcSetup'
import { ApiError } from '../../../composables/useApi'
import { lifecycleLaunchErrorMessage } from '../../../utils/hrLifecycleErrors'
import { HrSettlementWriteSchema, HrEosCaseSchema, HR_EOS_CASES } from '@liwan/contracts'
import { parseMoneyInput } from '../../../utils/moneyInput'

const query = (data: unknown = undefined) => ({ data: Vue.ref(data), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: vi.fn() })
const route = { params: { jobId: '7', departmentId: '1', employeeId: '3' }, query: {}, hash: '' }
const base = { reactive: Vue.reactive, useRoute: () => route, useRecordListPaths: () => Vue.ref([]), owningListBack: () => '/', useSsrQuerySeed: () => {}, ApiError }
const file = (path: string) => resolve(import.meta.dirname, '..', path)

async function render(filename: string, state: Record<string, unknown>) {
  const descriptor = parse(readFileSync(filename, 'utf8')).descriptor
  const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'hr-contract', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
  if (template.errors.length) throw template.errors[0]
  const render = new Function('Vue', ts.transpileModule(template.code, { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText)(Vue)
  const app = Vue.createSSRApp({ setup: () => Vue.proxyRefs(state), render })
  const slot = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, [slots.default?.(), slots.actions?.(), slots.aside?.()]) } })
  const names = ['SharedRecordPage', 'SharedIdentityCard', 'SharedRecordSection', 'SharedPropertiesPanel', 'SharedPropertyRow', 'SharedStatusBadge', 'SharedPageState', 'SharedFormActions', 'SharedInlineConfirm', 'UAlert', 'UFormField', 'USelect', 'UButton', 'UInput']
  for (const name of names) app.component(name, slot)
  return renderToString(app)
}

describe('HR record capability boundaries', () => {
  it('preserves an unreadable job department when saving another field', async () => {
    const update = vi.fn(async (_input: unknown) => ({}))
    const { state } = setupSfc(file('recruitment/jobs/[jobId].vue'), {}, {
      ...base, useAccess: () => ({ can: (key: string) => key !== 'hr.departments.read' }),
      useHrRecruitmentJob: () => query({ id: 7, name: 'Engineer', department: null, no_of_recruitment: 1, description: '', active: true }),
      useHrDepartments: () => query(), useUpdateHrRecruitmentJob: () => mutation(update),
    })
    state.form.name = 'Senior engineer'
    await state.submit()
    expect(update.mock.calls[0]?.[0]).toEqual({ id: 7, body: { name: 'Senior engineer', no_of_recruitment: 1, description: '', active: true } })
  })

  it('keeps a hired applicant out of pipeline actions even when its employee reference is hidden', async () => {
    const update = vi.fn()
    const reset = vi.fn()
    const refusal = vi.fn()
    const { state } = setupSfc(file('recruitment/[applicantId].vue'), {}, {
      ...base, useRoute: () => ({ ...route, params: { applicantId: '7' } }),
      useAccess: () => ({ can: (key: string) => key !== 'hr.employees.read' }),
      useHrRecruitmentApplicant: () => query({ id: 7, status: 'hired', active: true, employee: null, refuse_reason: null, job: null }),
      useHrRecruitmentStages: () => query({ items: [] }), useHrRecruitmentRefuseReasons: () => query({ items: [] }),
      useUpdateHrApplicant: () => mutation(update), useResetHrApplicant: () => mutation(reset), useRefuseHrApplicant: () => mutation(refusal), useHireHrApplicant: () => mutation(vi.fn()),
      HR_APPLICANT_PRIORITIES: ['0', '1', '2', '3'], hrApplicantPriorityKey: String, hrApplicantBadge: () => ({ tone: 'neutral', labelKey: 'hired' }),
      formatDate: String, formatDateTime: String,
    })
    expect(state.openToPipeline.value).toBe(false)
    await state.changeStage('1')
    await state.confirmReset()
    state.refuseReasonId.value = 1
    await state.confirmRefuse()
    expect(update).not.toHaveBeenCalled()
    expect(reset).not.toHaveBeenCalled()
    expect(refusal).not.toHaveBeenCalled()
  })

  const applicantPage = (applicant: Record<string, unknown>, can: (key: string) => boolean) => {
    const calls = { update: vi.fn(async (_input: unknown) => ({})), reset: vi.fn(async (_input: unknown) => ({})), refusal: vi.fn(async (_input: unknown) => ({})) }
    const filename = file('recruitment/[applicantId].vue')
    const { state } = setupSfc(filename, {}, {
      ...base, useRoute: () => ({ ...route, params: { applicantId: '7' } }), useAccess: () => ({ can }),
      useHrRecruitmentApplicant: () => query({ id: 7, active: true, employee: null, refuse_reason: null, job: null, stage: null, priority: '0', ...applicant }),
      useHrRecruitmentStages: () => query({ items: [] }), useHrRecruitmentRefuseReasons: () => query({ items: [] }),
      useUpdateHrApplicant: () => mutation(calls.update), useResetHrApplicant: () => mutation(calls.reset), useRefuseHrApplicant: () => mutation(calls.refusal), useHireHrApplicant: () => mutation(vi.fn()),
      HR_APPLICANT_PRIORITIES: ['0', '1', '2', '3'], hrApplicantPriorityKey: String, hrApplicantBadge: () => ({ tone: 'neutral', labelKey: 'hired' }),
      formatDate: String, formatDateTime: String,
    })
    return { filename, state, calls }
  }

  it('keeps every action for an applicant in a hired stage with no employee', async () => {
    const { filename, state, calls } = applicantPage({ status: 'hired' }, () => true)
    const html = await render(filename, { ...state })
    for (const action of ['hire', 'reset', 'refuse']) expect(html).toContain(`data-testid="hr-recruitment-${action}"`)
    await state.changeStage('1')
    await state.confirmReset()
    state.refuseReasonId.value = 1
    await state.confirmRefuse()
    expect(calls.update).toHaveBeenCalled()
    expect(calls.reset).toHaveBeenCalled()
    expect(calls.refusal).toHaveBeenCalled()
  })

  it('locks an applicant that has an employee', async () => {
    const { filename, state, calls } = applicantPage({ status: 'ongoing', employee: { id: 3, name: 'Hired' } }, () => true)
    const html = await render(filename, { ...state, NuxtLink: 'a' })
    for (const action of ['hire', 'reset', 'refuse']) expect(html).not.toContain(`data-testid="hr-recruitment-${action}"`)
    await state.changeStage('1')
    expect(calls.update).not.toHaveBeenCalled()
  })

  it('lets a recruiter without employee read refuse an applicant', async () => {
    const { filename, state, calls } = applicantPage({ status: 'ongoing' }, key => key === 'hr.recruitment.manage')
    const html = await render(filename, { ...state })
    expect(html).toContain('data-testid="hr-recruitment-refuse"')
    expect(html).not.toContain('data-testid="hr-recruitment-hire"')
    state.refuseReasonId.value = 1
    await state.confirmRefuse()
    expect(calls.refusal).toHaveBeenCalled()
  })

  it.each(['departments/new.vue', 'departments/[departmentId]/edit.vue'])('%s does not load or wait for employees without employee read', (path) => {
    let employeeEnabled = true
    const { state } = setupSfc(file(path), {}, {
      ...base, DepartmentForm: {}, useRouter: () => ({}), useAccess: () => ({ can: (key: string) => key !== 'hr.employees.read' }),
      useHrDepartments: () => query({ items: [], total: 0 }), useHrDepartment: () => query({ id: 1, name: 'Engineering' }),
      useHrEmployees: (_params: unknown, enabled: Vue.ComputedRef<boolean>) => { employeeEnabled = enabled?.value ?? true; return query() },
    })
    expect(employeeEnabled).toBe(false)
    expect(state.initialDataReady.value).toBe(true)
  })

  it('lets an approval-only caller confirm a server-authorized settlement', async () => {
    const filename = resolve(import.meta.dirname, '../../../components/hr/payroll/EosSettlementSection.vue')
    const { state } = setupSfc(filename, { settlement: { state: 'draft', can_confirm: true, revision: 2, case: 'resignation', open_deductions: 0 }, estimate: null, canManage: false, saving: false, confirming: false, error: '', conflict: false }, {
      _mergeModels: (a: object, b: object) => ({ ...a, ...b }), _useModel: () => Vue.ref(null), HrSettlementWriteSchema, HrEosCaseSchema, HR_EOS_CASES, parseMoneyInput,
      formatPayrollAmount: String, payrollCurrencyLabel: () => 'SAR', formatDate: String,
    })
    const html = await render(filename, { ...state, settlement: { state: 'draft', can_confirm: true }, canManage: false })
    expect(html).toContain('data-testid="hr-eos-confirm"')
    expect(html).not.toContain('data-testid="hr-eos-save"')
  })

  it.each([false, true])('only loads an employee settlement after a recorded departure (%s), without offboarding access', (recorded) => {
    let settlementEmployeeId = -1
    const departure = { employee: { id: 3, name: 'Leaver' }, active: true, departure_date: recorded ? '2026-12-28' : null, reason: null, description: null }
    const { state } = setupSfc(file('employees/[employeeId].vue'), {}, {
      ...base, EMPLOYEE_LIST_PATHS: ['/hr'], recordChildTo: (path: string) => path, hrAccessBadge: () => ({ tone: 'neutral', labelKey: 'account' }), useRoute: () => ({ ...route, path: '/hr/employees/3' }),
      useAccess: () => ({ can: (key: string) => ['hr.employees.read', 'hr.payroll.read'].includes(key), mayDecide: Vue.ref(true) }),
      useMe: () => ({ me: Vue.ref(null) }), useEmployeeAccountBridge: () => ({ available: Vue.ref(false) }),
      useHrEmployee: () => query({ id: 3, name: 'Leaver', active: true }), useHrEmployeeDeparture: () => query(departure),
      useHrCompensation: () => query(), useArchiveHrEmployee: () => ({ ...mutation(vi.fn()), error: Vue.ref(null), reset: vi.fn() }), useUnarchiveHrEmployee: () => mutation(vi.fn()),
      useHrSettlement: (id: Vue.ComputedRef<number>) => { settlementEmployeeId = id.value; return query() },
      useHrEosEstimate: () => query(), useSaveHrSettlement: () => mutation(vi.fn()), useConfirmHrSettlement: () => mutation(vi.fn()),
      usePayrollConflict: () => ({ failure: Vue.ref(null), conflict: Vue.ref(false), reloading: Vue.ref(false), reloadFailure: Vue.ref(null), reload: vi.fn() }),
      EmployeeCard: {}, EmployeeProperties: {}, CompensationSection: {}, EosSettlementSection: {}, formatDate: String, payrollErrorMessage: () => '',
    })
    expect(state.canReadDeparture.value).toBe(true)
    expect(state.canReadPayroll.value).toBe(true)
    expect(settlementEmployeeId).toBe(recorded ? 3 : 0)
  })

  it('keeps the clearance launch form after a failed launch and explains the code', async () => {
    const filename = file('offboarding/[employeeId].vue')
    const departure = { employee: { id: 3, name: 'Leaver' }, clearance: { run_id: null, total: 0, done: 0 }, reason: null }
    const { state } = setupSfc(filename, {}, {
      ...base, formatDate: String, RunSteps: {}, RunCancel: {}, EosSettlementSection: {}, DepartureForm: {}, safeReturnTo: () => '/', useAccess: () => ({ can: (key: string) => key === 'hr.offboarding.manage' }),
      useHrDeparture: () => query(departure), useHrOffboardingRun: () => query(), useHrEquipmentList: () => query(),
      useCompleteHrOffboardingStep: () => mutation(vi.fn()), useCancelHrOffboardingRun: () => mutation(vi.fn()),
      useHrOffboardingPlans: () => query({ items: [{ id: 2, name: 'Standard' }], total: 1 }),
      useLaunchHrOffboardingRun: () => mutation(async () => { throw new ApiError(422, 'manager_missing', 'manager missing') }),
      useHrSettlement: () => query(), useHrEosEstimate: () => query(), useSaveHrSettlement: () => mutation(vi.fn()), useConfirmHrSettlement: () => mutation(vi.fn()),
      usePayrollConflict: () => ({ failure: Vue.ref(null), conflict: Vue.ref(false), reloading: Vue.ref(false), reloadFailure: Vue.ref(null), reload: vi.fn() }),
      payrollErrorMessage: () => '', lifecycleLaunchErrorMessage,
    })
    state.clearancePlanId.value = 2
    await state.startClearance()
    const html = await render(filename, { ...state, RunSteps: 'div', RunCancel: 'div', EosSettlementSection: 'div', DepartureForm: 'div' })
    expect(html).toContain('data-testid="hr-clearance-launch"')
    expect(html).toContain('hr.lifecycleErrors.manager_missing')
  })
})
