import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { compileScript, parse } from '@vue/compiler-sfc'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import ts from 'typescript'
import { saveErrorMessage } from '../../../utils/formFeedback'
import { ApiError } from '../../../composables/useApi'

const filename = resolve(dirname(fileURLToPath(import.meta.url)), '../EmployeeGeneralForm.vue')
const source = readFileSync(filename, 'utf8')

function loadComponent({ supportLocked = false, mutate = async (_body: unknown): Promise<unknown> => ({}) } = {}) {
  const script = compileScript(parse(source, { filename }).descriptor, { id: 'employee-general-form-test' }).content
  const code = ts.transpileModule(script, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText
  const module = { exports: {} as Record<string, unknown> }
  const createMutation = () => ({ mutateAsync: mutate, isPending: Vue.ref(false) })
  const focusFormField = vi.fn(() => true)
  const require = (name: string) => {
    if (name === 'vue') return Vue
    if (name === '@liwan/ui/app/utils/formErrors') return { focusFormField }
    if (name === '@/utils/formFeedback') return { saveErrorMessage }
    if (name === '@/composables/useApi') return { ApiError }
    if (name === '@/composables/useHrCountries') return { useHrCountries: () => ({ data: Vue.ref({ items: [{ id: 192, name: 'Saudi Arabia', code: 'SA' }], total: 1 }), isFetching: Vue.ref(false) }) }
    if (name === '@/components/hr/EmployeeSearchSelect.vue') return { __esModule: true, default: {} }
    if (name === '@/composables/settings/useApprovalSettingsLock') return { useApprovalSettingsLock: () => ({ locked: Vue.ref(supportLocked), reason: Vue.ref(undefined) }) }
    if (name === '@vueuse/core') return { refDebounced: (value: Vue.Ref<string>) => value }
    if (name === '@/composables/useHrEmployees') return {
      useCreateHrEmployee: createMutation,
      useUpdateHrEmployee: createMutation,
    }
    throw new Error(`Unexpected import: ${name}`)
  }
  new Function('require', 'module', 'exports', 'useI18n', 'useHydrated', 'useAccess', 'useToast', 'ref', 'computed', 'watch', 'nextTick', code)(
    require,
    module,
    module.exports,
    () => ({ t: (key: string) => key }),
    () => Vue.ref(true),
    () => ({ can: () => true }),
    () => ({ add: () => {} }),
    Vue.ref,
    Vue.computed,
    Vue.watch,
    Vue.nextTick,
  )
  return module.exports.default as { setup: (props: unknown, context: unknown) => Record<string, unknown> }
}

describe('EmployeeGeneralForm production setup', () => {
  it('leaves the fields a locked support account may not change out of its writes', async () => {
    const mutate = vi.fn(async (_body: unknown) => ({ id: 7 }))
    const component = loadComponent({ supportLocked: true, mutate })
    const base = { departments: [], employees: [] }
    const setup = (employee: unknown) => component.setup(Vue.reactive({ ...base, employee }), { expose: () => {}, emit: vi.fn() }) as { name: Vue.Ref<string>; submit: () => Promise<void> }

    const created = setup(null)
    created.name.value = 'Mona'
    await created.submit()
    expect(mutate.mock.lastCall![0]).not.toHaveProperty('parent_id')
    expect(mutate.mock.lastCall![0]).toHaveProperty('work_email')

    await setup({ id: 7, name: 'Mona', work_email: 'mona@example.test', work_phone: '1', job_title: '', department: null, manager: null, nationality: null, user_id: 3, access: null }).submit()
    const { patch } = mutate.mock.lastCall![0] as { patch: Record<string, unknown> }
    for (const field of ['parent_id', 'work_email', 'work_phone']) expect(patch).not.toHaveProperty(field)
  })

  it('seeds managerId from the saved remote manager and exposes multiple validation errors for summary', async () => {
    const component = loadComponent()
    const props = Vue.reactive({
      employee: {
        id: 7,
        name: '',
        work_email: '',
        work_phone: '',
        job_title: '',
        department: null,
        manager: { id: 99, name: 'Current manager' },
        nationality: { id: 66, name: 'Egypt' },
        contract: { start_date: '2026-06-01', end_date: '2026-05-01', probation_end_date: null, identity_expiry_date: null, notice_period_days: 30 },
        access: null,
      },
      departments: [],
      employees: [{ id: 1, name: 'First page employee' }],
    })
    const state = component.setup(props, { emit: () => {}, expose: () => {} })
    expect((state.managerId as Vue.Ref<number | null>).value).toBe(99)
    await (state.submit as () => Promise<void>)()
    expect((state.summaryErrors as Vue.ComputedRef<Array<{ field: string }>>).value.map(item => item.field)).toEqual(['name', 'contract.end_date'])
  })

  it('offers the saved nationality beside the searched countries and loads it into the form state', () => {
    const component = loadComponent()
    const props = Vue.reactive({
      employee: {
        id: 7, name: 'Employee', work_email: '', work_phone: '', job_title: '', department: null,
        manager: null, nationality: { id: 66, name: 'Egypt' }, access: null,
      },
      departments: [],
      employees: [],
    })
    const state = component.setup(props, { emit: () => {}, expose: () => {} })
    const items = (state.countryItems as Vue.ComputedRef<Array<{ value: number; label: string }>>).value
    expect(items).toEqual([{ value: 66, label: 'Egypt' }, { value: 192, label: 'Saudi Arabia' }])
    expect((state.nationalityId as Vue.Ref<number | null>).value).toBe(66)
  })
  it('accepts the number a number input emits for the notice period', () => {
    const component = loadComponent()
    const props = Vue.reactive({ employee: null, departments: [], employees: [] })
    const state = component.setup(props, { emit: () => {}, expose: () => {} })
    const notice = state.noticeDays as Vue.Ref<string | number>
    const valid = state.noticeValid as Vue.ComputedRef<boolean>
    notice.value = 30
    expect(valid.value).toBe(true)
    notice.value = ''
    expect(valid.value).toBe(false)
  })
})
