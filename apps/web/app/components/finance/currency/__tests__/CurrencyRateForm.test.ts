import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { renderToString } from 'vue/server-renderer'
import type { FinanceCurrencyRate } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../../composables/useApi'
import * as model from '../currencyModel'
import CurrencyRateForm from '../CurrencyRateForm.vue'

const RATE: FinanceCurrencyRate = { id: 12, date: '2026-11-30', rate: 3.75, company_id: 1 }
const TODAY = '2026-12-17'
const api = vi.hoisted(() => ({ create: vi.fn(), update: vi.fn() }))

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/composables/finance/financeFiscalSetup', () => ({ financeToday: () => TODAY }))
vi.mock('@/composables/finance/useFinanceCurrency', () => ({
  useCreateCurrencyRate: () => ({ mutateAsync: api.create, isPending: Vue.ref(false) }),
  useUpdateCurrencyRate: () => ({ mutateAsync: api.update, isPending: Vue.ref(false) }),
}))

afterEach(() => {
  api.create.mockReset()
  api.update.mockReset()
  vi.unstubAllGlobals()
})

const formFile = resolve(import.meta.dirname, '../CurrencyRateForm.vue')
const translator = (key: string, params?: Record<string, unknown>) =>
  key === 'financeCurrency.rates.equation' && params
    ? `1 ${params.code} = ${params.rate} ${params.company}`
    : key

/** The real `<script setup>` of the rate form, driven with its template compiled away and only the network stubbed. */
function loadForm() {
  const descriptor = parse(readFileSync(formFile, 'utf8'), { filename: formFile }).descriptor
  const compiled = compileScript(descriptor, { id: 'currency-rate-form', inlineTemplate: false }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  const js = ts.transpileModule(compiled, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  return { js }
}

type RateFormState = {
  draft: { date: string | null; rate: string }
  saved: Vue.Ref<boolean>
  attempted: Vue.Ref<boolean>
  refused: Vue.Ref<unknown>
  dirty: Vue.ComputedRef<boolean>
  pending: Vue.ComputedRef<boolean>
  formError: Vue.ComputedRef<string>
  fieldError: (field: 'date' | 'rate') => string | undefined
  submit: () => Promise<void>
}

function mountForm(options: { rate?: FinanceCurrencyRate; hydrated?: boolean } = {}) {
  const { js } = loadForm()
  let hydrated = options.hydrated ?? true
  const bindings: Record<string, unknown> = {
    _defineComponent: Vue.defineComponent,
    ref: Vue.ref, reactive: Vue.reactive, computed: Vue.computed, nextTick: Vue.nextTick,
    useHydrated: () => Vue.ref(hydrated),
    useI18n: () => ({ t: translator }),
    ApiError, ...model,
    useCreateCurrencyRate: () => ({ mutateAsync: api.create, isPending: Vue.ref(false) }),
    useUpdateCurrencyRate: () => ({ mutateAsync: api.update, isPending: Vue.ref(false) }),
    financeToday: () => TODAY,
  }
  const component = new Function(...Object.keys(bindings), js)(...Object.values(bindings)) as {
    setup: (props: Record<string, unknown>, ctx: Record<string, unknown>) => RateFormState
  }
  const props = Vue.reactive<Record<string, unknown>>({
    code: 'USD', companyCurrency: 'SAR', backTo: '/settings/apps/finance/currencies/USD',
    ...(options.rate ? { rate: options.rate } : {}),
  })
  const emitted: string[] = []
  const state = component.setup(props, { emit: (event: string) => { emitted.push(event) }, expose: () => {}, attrs: {}, slots: {} })
  return {
    state,
    emitted,
    props,
    setHydrated: (value: boolean) => { hydrated = value },
  }
}

/** One server render of the form's template over stubbed shared pieces, for the markup the reader sees. */
async function renderMarkup(options: { rate?: FinanceCurrencyRate; hydrated?: boolean } = {}) {
  const hydrated = options.hydrated ?? true
  vi.stubGlobal('reactive', Vue.reactive)
  vi.stubGlobal('computed', Vue.computed)
  vi.stubGlobal('ref', Vue.ref)
  vi.stubGlobal('nextTick', Vue.nextTick)
  vi.stubGlobal('useHydrated', () => Vue.ref(hydrated))
  vi.stubGlobal('useI18n', () => ({ t: translator }))
  const app = Vue.createSSRApp(CurrencyRateForm, {
    code: 'USD', companyCurrency: 'SAR', backTo: '/settings/apps/finance/currencies/USD', ...(options.rate ? { rate: options.rate } : {}),
  })
  const pass = (tag: string) => Vue.defineComponent({ inheritAttrs: true, setup: (_, { slots, attrs }) => () => Vue.h(tag, attrs, slots.default?.()) })
  app.component('SharedUnsavedChanges', Vue.defineComponent({ props: ['dirty'], setup: (p, { attrs }) => () => Vue.h('div', { ...attrs, 'data-dirty': String(p.dirty) }) }))
    .component('SharedFormSection', pass('section'))
    .component('SharedFormActions', pass('footer'))
    .component('SharedDateField', Vue.defineComponent({ props: ['modelValue', 'id', 'disabled'], setup: p => () => Vue.h('button', { id: p.id, disabled: p.disabled, 'data-date': p.modelValue ?? '' }, String(p.modelValue ?? '')) }))
    .component('UForm', pass('form'))
    .component('UFormField', Vue.defineComponent({
      props: ['label', 'error', 'help', 'name'],
      setup: (p, { slots }) => () => Vue.h('div', { 'data-field': p.name, 'data-error': p.error ?? '' }, [
        Vue.h('label', p.label),
        slots.default?.(),
        ...(p.help ? [Vue.h('p', { 'data-help': '' }, p.help)] : []),
      ]),
    }))
    .component('UAlert', Vue.defineComponent({ props: ['title'], setup: (p, { attrs }) => () => Vue.h('div', { ...attrs, role: 'alert' }, p.title) }))
    .component('UInput', Vue.defineComponent({ props: ['modelValue', 'disabled', 'id'], setup: (p, { attrs }) => () => Vue.h('input', { ...attrs, id: p.id, value: p.modelValue, disabled: p.disabled }) }))
    .component('UButton', Vue.defineComponent({ props: ['label', 'disabled', 'type', 'loading'], setup: (p, { attrs }) => () => Vue.h('button', { ...attrs, type: p.type ?? 'button', disabled: p.disabled }, p.label) }))
  return await renderToString(app)
}

async function settle() {
  for (let index = 0; index < 3; index++) await new Promise(resolve => setTimeout(resolve, 0))
  await Vue.nextTick()
}

function fieldError(state: RateFormState) {
  return { date: state.fieldError('date'), rate: state.fieldError('rate') }
}

describe('CurrencyRateForm creation', () => {
  it('starts on today with an empty rate and sends nothing before a save attempt', async () => {
    const { state, emitted } = mountForm()
    expect(state.draft).toEqual({ date: TODAY, rate: '' })
    expect(state.dirty.value).toBe(false)
    expect(state.formError.value).toBe('')
    expect(fieldError(state)).toEqual({ date: undefined, rate: undefined })
    await state.submit()
    expect(api.create).not.toHaveBeenCalled()
    expect(emitted).toEqual([])
    expect(fieldError(state).rate).toBe('financeCurrency.rates.form.rateInvalid')
    expect(state.dirty.value).toBe(false)
  })

  it('refuses an invalid rate and a missing day before sending anything', async () => {
    const { state } = mountForm()
    state.draft.rate = 'abc'
    state.draft.date = null
    await state.submit()
    expect(api.create).not.toHaveBeenCalled()
    expect(fieldError(state)).toEqual({
      date: 'financeCurrency.rates.form.dateRequired',
      rate: 'financeCurrency.rates.form.rateInvalid',
    })
  })

  it('creates the rate with the day and the parsed number, then marks the form saved and clean', async () => {
    api.create.mockResolvedValue({ id: 13, date: '2026-11-30', rate: 3.75, company_id: 1 })
    const { state, emitted } = mountForm()
    state.draft.date = '2026-11-30'
    state.draft.rate = ' 3.75 '
    expect(state.dirty.value).toBe(true)
    await state.submit()
    await settle()
    expect(api.create).toHaveBeenCalledExactlyOnceWith({ code: 'USD', body: { date: '2026-11-30', rate: 3.75 } })
    expect(api.update).not.toHaveBeenCalled()
    expect(emitted).toEqual(['saved'])
    expect(state.saved.value).toBe(true)
    expect(state.dirty.value).toBe(false)
    expect(fieldError(state)).toEqual({ date: undefined, rate: undefined })
  })

  it('shows a refusal under the field it names and keeps the draft dirty', async () => {
    api.create.mockRejectedValue(new ApiError(422, 'period_locked', 'server text', 'date'))
    const { state, emitted } = mountForm()
    state.draft.date = '2026-10-31'
    state.draft.rate = '3.75'
    await state.submit()
    await settle()
    expect(api.create).toHaveBeenCalledOnce()
    expect(fieldError(state).date).toBe('financeCurrency.errors.period_locked')
    expect(fieldError(state).rate).toBeUndefined()
    expect(state.formError.value).toBe('')
    expect(emitted).toEqual([])
    expect(state.dirty.value).toBe(true)
  })

  it('shows a general refusal, such as a duplicate day, above the form', async () => {
    api.create.mockRejectedValue(new ApiError(409, 'rate_exists', 'server text'))
    const { state, emitted } = mountForm()
    state.draft.rate = '3.75'
    await state.submit()
    await settle()
    expect(state.formError.value).toBe('financeCurrency.errors.rate_exists')
    expect(fieldError(state).date).toBeUndefined()
    expect(emitted).toEqual([])
  })

  it('sends nothing before hydration and shows the submit button disabled', async () => {
    const { state } = mountForm({ hydrated: false })
    state.draft.rate = '3.75'
    await state.submit()
    expect(api.create).not.toHaveBeenCalled()
    expect(await renderMarkup({ hydrated: false })).toMatch(/<button\b[^>]*data-testid="finance-rate-submit"[^>]*disabled/)
  })
})

describe('CurrencyRateForm editing', () => {
  it('keeps the saved day fixed, shows the saved rate and the current equation', async () => {
    const html = await renderMarkup({ rate: RATE })
    expect(html).toMatch(/<input\b[^>]*id="finance-rate-date"[^>]*disabled/)
    expect(html).toContain('financeCurrency.rates.form.saved')
    expect(html).toContain('3.75')
    expect(html).toContain('1 USD = 3.75 SAR')
  })

  it('sends only the new rate with the rate it was read with', async () => {
    api.update.mockResolvedValue({ ...RATE, rate: 3.8 })
    const { state, emitted } = mountForm({ rate: RATE })
    expect(state.draft).toEqual({ date: '2026-11-30', rate: '3.75' })
    expect(state.dirty.value).toBe(false)
    state.draft.rate = '3.8'
    expect(state.dirty.value).toBe(true)
    await state.submit()
    await settle()
    expect(api.update).toHaveBeenCalledExactlyOnceWith({ id: 12, body: { rate: 3.8, expected_rate: 3.75 } })
    expect(api.create).not.toHaveBeenCalled()
    expect(emitted).toEqual(['saved'])
    expect(state.dirty.value).toBe(false)
  })

  it('ignores a cleared day when editing and still sends the new rate', async () => {
    api.update.mockResolvedValue({ ...RATE, rate: 3.9 })
    const { state } = mountForm({ rate: RATE })
    state.draft.date = null
    state.draft.rate = '3.9'
    await state.submit()
    await settle()
    expect(api.update).toHaveBeenCalledExactlyOnceWith({ id: 12, body: { rate: 3.9, expected_rate: 3.75 } })
  })

  it('asks the page to reload on a stale rate and tells the reader why', async () => {
    api.update.mockRejectedValue(new ApiError(409, 'conflict', 'server text'))
    const { state, emitted } = mountForm({ rate: RATE })
    state.draft.rate = '3.9'
    await state.submit()
    await settle()
    expect(emitted).toEqual(['conflict'])
    expect(state.formError.value).toBe('financeCurrency.errors.conflict')
    expect(state.dirty.value).toBe(true)
  })
})
