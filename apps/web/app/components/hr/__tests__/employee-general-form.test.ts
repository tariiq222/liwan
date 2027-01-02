import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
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

describe('EmployeeGeneralForm stepped mode', () => {
  const descriptor = parse(source, { filename }).descriptor
  async function renderForm(state: Record<string, unknown>, props: Record<string, unknown>) {
    const compiled = compileTemplate({
      source: descriptor.template!.content,
      filename,
      id: 'employee-general-form-test',
      compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] },
    })
    const code = ts.transpileModule(compiled.code, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
    }).outputText
    const render = new Function('Vue', code)(Vue)
    const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ ...props, ...state, props }), render }))
    for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) {
      app.component(name, Vue.defineComponent({
        inheritAttrs: false,
        setup(_, { attrs, slots }) {
          return () => Vue.h(name, attrs, slots.default?.())
        },
      }))
    }
    return renderToString(app)
  }

  const stepTag = (markup: string, step: 'general' | 'assignment') =>
    markup.match(new RegExp(`<div[^>]*data-testid="hr-employee-step-${step}"[^>]*>`))?.[0] ?? ''

  it('toggles steps with v-show, renders stepped actions, and keeps non-stepped edit mode intact', async () => {
    const component = loadComponent()
    for (const activeStep of ['general', 'assignment'] as const) {
      const props = Vue.reactive({ employee: null, departments: [], employees: [], backTo: '/hr', activeStep })
      const state = component.setup(props, { emit: () => {}, expose: () => {} })
      const markup = await renderForm(state, props)
      for (const step of ['general', 'assignment'] as const) {
        const tag = stepTag(markup, step)
        if (step === activeStep) expect(tag).not.toContain('display:none')
        else expect(tag).toContain('display:none')
      }
      if (activeStep === 'general') {
        expect(markup).toContain('data-testid="hr-employee-next"')
        expect(markup).not.toContain('data-testid="hr-employee-prev"')
        expect(markup).not.toContain('data-testid="hr-employee-submit"')
      } else {
        expect(markup).toContain('data-testid="hr-employee-prev"')
        expect(markup).not.toContain('data-testid="hr-employee-next"')
        expect(markup).toContain('data-testid="hr-employee-submit"')
      }
    }

    const fullProps = Vue.reactive({ employee: null, departments: [], employees: [], backTo: '/hr' })
    const fullState = component.setup(fullProps, { emit: () => {}, expose: () => {} })
    const fullMarkup = await renderForm(fullState, fullProps)
    expect(stepTag(fullMarkup, 'general')).not.toContain('display:none')
    expect(stepTag(fullMarkup, 'assignment')).not.toContain('display:none')
    expect(fullMarkup).not.toContain('data-testid="hr-employee-next"')
    expect(fullMarkup).toContain('data-testid="hr-employee-submit"')
  })

  it('validates general step, advances via next, submits on assignment, and maps server field errors', async () => {
    const mutate = vi.fn(async (_body: unknown) => ({ id: 15 }))
    const component = loadComponent({ mutate })
    const emitted: Array<[string, unknown]> = []
    const exposed: Record<string, unknown> = {}
    const props = Vue.reactive({ employee: null, departments: [], employees: [], backTo: '/hr', activeStep: 'general' as 'general' | 'assignment' })
    const state = component.setup(props, {
      emit: (name: string, value: unknown) => emitted.push([name, value]),
      expose: (value?: Record<string, unknown>) => { if (value) Object.assign(exposed, value) },
    }) as Record<string, any>

    expect(typeof exposed.validateStep).toBe('function')
    expect(exposed.isPending).toBeDefined()
    expect(state.validateStep('general')).toBe(false)
    expect(state.fieldError('name')).toBe('hr.employee.nameRequired')

    state.name.value = 'سارة'
    expect(state.validateStep('general')).toBe(true)
    expect(state.validateStep('assignment')).toBe(true)

    await state.onFormSubmit()
    expect(mutate).not.toHaveBeenCalled()
    expect(emitted).toEqual([['next', undefined]])

    props.activeStep = 'assignment'
    await state.onFormSubmit()
    expect(mutate).toHaveBeenCalledOnce()
    expect(emitted).toContainEqual(['saved', { id: 15 }])

    const failing = loadComponent({
      mutate: async () => { throw new ApiError(422, 'invalid', 'البريد مستخدم', 'work_email') },
    })
    const failEmitted: Array<[string, unknown]> = []
    const failProps = Vue.reactive({ employee: null, departments: [], employees: [], backTo: '/hr', activeStep: 'assignment' as const })
    const failState = failing.setup(failProps, {
      emit: (name: string, value: unknown) => failEmitted.push([name, value]),
      expose: () => {},
    }) as Record<string, any>
    failState.name.value = 'سارة'
    await failState.submit()
    expect(failEmitted).toEqual([['error-step', 'general']])
    expect(failState.fieldError('work_email')).toBe('البريد مستخدم')
  })
})

describe('EmployeeGeneralForm employee number', () => {
  const saved = (employee_number: string | null) => ({
    id: 7, name: 'Mona', work_email: '', work_phone: '', job_title: '', department: null, manager: null,
    nationality: null, user_id: null, access: null, joined_on: null, employee_number,
  })
  function open(employee: unknown, mutate: (body: unknown) => Promise<unknown>) {
    const props = Vue.reactive({ employee, departments: [], employees: [] })
    const state = loadComponent({ mutate }).setup(props, { emit: () => {}, expose: () => {} }) as Record<string, any>
    state.name.value = 'Mona'
    return state
  }

  it('saves the trimmed number on create and leaves an empty one out', async () => {
    const mutate = vi.fn(async (_body: unknown) => ({ id: 7 }))
    const state = open(null, mutate)
    await state.submit()
    expect(mutate.mock.lastCall![0]).not.toHaveProperty('employee_number')
    state.employeeNumber.value = ' E1001 '
    await state.submit()
    expect(mutate.mock.lastCall![0]).toHaveProperty('employee_number', 'E1001')
  })

  it('patches the number only when changed and clears it with null', async () => {
    const mutate = vi.fn(async (_body: unknown) => ({ id: 7 }))
    const state = open(saved('E1001'), mutate)
    const patch = () => (mutate.mock.lastCall![0] as { patch: Record<string, unknown> }).patch
    await state.submit()
    expect(patch()).not.toHaveProperty('employee_number')
    state.employeeNumber.value = 'E2002'
    await state.submit()
    expect(patch()).toHaveProperty('employee_number', 'E2002')
    state.employeeNumber.value = '  '
    await state.submit()
    expect(patch()).toHaveProperty('employee_number', null)
  })

  it('refuses a badly formed number on the field before any request', async () => {
    const mutate = vi.fn(async (_body: unknown) => ({ id: 7 }))
    const state = open(null, mutate)
    for (const number of ['ab-1', 'A'.repeat(19)]) {
      state.employeeNumber.value = number
      await Vue.nextTick()
      await state.submit()
      expect(state.fieldError('employee_number')).toBe('hr.employee.employeeNumberInvalid')
      expect(state.validateStep('general')).toBe(false)
    }
    expect(mutate).not.toHaveBeenCalled()
  })

  it('puts a server refusal on the field and the general step in the form\'s own words', async () => {
    const emitted: unknown[][] = []
    const failing = loadComponent({ mutate: async () => { throw new ApiError(422, 'invalid', 'employee_number is already used by another employee', 'employee_number') } })
    const props = Vue.reactive({ employee: null, departments: [], employees: [], activeStep: 'assignment' as const })
    const state = failing.setup(props, { emit: (...event: unknown[]) => emitted.push(event), expose: () => {} }) as Record<string, any>
    state.name.value = 'Mona'
    state.employeeNumber.value = 'E1001'
    await state.submit()
    expect(emitted).toEqual([['error-step', 'general']])
    expect(state.fieldError('employee_number')).toBe('hr.employee.employeeNumberTaken')
    expect(state.errorMessage.value).toBe('hr.employee.employeeNumberTaken')
  })

  it('drops the taken refusal once the number is edited, and keeps other server errors', async () => {
    const refusedOn = async (field: string) => {
      const state = open(null, async () => { throw new ApiError(422, 'invalid', 'refused', field) })
      state.employeeNumber.value = 'E1001'
      await Vue.nextTick()
      await state.submit()
      expect(state.formError.value).toBeInstanceOf(ApiError)
      state.employeeNumber.value = 'E1002'
      await Vue.nextTick()
      return state
    }
    const taken = await refusedOn('employee_number')
    expect(taken.fieldError('employee_number')).toBeUndefined()
    expect(taken.errorMessage.value).toBeUndefined()
    const other = await refusedOn('work_email')
    expect(other.fieldError('work_email')).toBe('refused')
  })
})
