import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { HrInsurancePlan, HrInsuranceProvider } from '@liwan/contracts'
import { ApiError } from '../../../../composables/useApi'
import { isHrInsuranceConflict } from '../../../../composables/useHrInsurance'

const filename = resolve(import.meta.dirname, '../PlanForm.vue')
const source = readFileSync(filename, 'utf8')
const descriptor = parse(source, { filename }).descriptor

type PlanStep = 'plan' | 'validity'

const PROVIDERS: HrInsuranceProvider[] = [
  { id: 1, name: 'Bupa', active: true, revision: 1 } as HrInsuranceProvider,
]

const CREATED: HrInsurancePlan = {
  id: 14,
  provider: { id: 1, name: 'Bupa' },
  name: 'Gold',
  tier: 'VIP',
  policy_number: 'POL-1',
  valid_from: '2026-01-01',
  valid_to: '2026-12-31',
  annual_premium: 4200,
  state: 'active',
  expires_in_days: 90,
  active: true,
  revision: 1,
}

function mountForm(
  props: { activeStep?: PlanStep; plan?: HrInsurancePlan } = {},
  createImpl?: (body: unknown) => Promise<unknown>,
) {
  const script = compileScript(descriptor, { id: 'hr-insurance-plan-form' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  const code = ts.transpileModule(script, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  const create = vi.fn(createImpl ?? (async () => CREATED))
  const patch = vi.fn(async () => CREATED)
  const emitted: Array<[string, unknown]> = []
  const exposed: Record<string, unknown> = {}
  const bindings = {
    _defineComponent: Vue.defineComponent,
    ref: Vue.ref,
    computed: Vue.computed,
    watch: Vue.watch,
    nextTick: Vue.nextTick,
    useI18n: () => ({ t: (key: string) => key }),
    useHydrated: () => Vue.ref(true),
    useCreateHrInsurancePlan: () => ({ mutateAsync: create, isPending: Vue.ref(false) }),
    usePatchHrInsurancePlan: () => ({ mutateAsync: patch, isPending: Vue.ref(false) }),
    ApiError,
    isHrInsuranceConflict,
  }
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const reactiveProps = Vue.reactive({
    providers: PROVIDERS,
    backTo: '/hr/insurance',
    ...props,
  })
  const scope = Vue.effectScope()
  const state = Vue.proxyRefs(scope.run(() => component.setup(reactiveProps, {
    expose: (value?: Record<string, unknown>) => { if (value) Object.assign(exposed, value) },
    emit: (name: string, value: unknown) => { emitted.push([name, value]) },
  })))
  return { state, props: reactiveProps, exposed, create, patch, emitted, stop: () => scope.stop() }
}

async function renderForm(state: Record<string, unknown>, props: Record<string, unknown>) {
  const compiled = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: 'hr-insurance-plan-form',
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

const stepTag = (markup: string, step: PlanStep) =>
  markup.match(new RegExp(`<div[^>]*data-testid="hr-insurance-plan-step-${step}"[^>]*>`))?.[0] ?? ''

describe('hr/insurance/PlanForm stepped mode', () => {
  it('shows only the active step via v-show and renders stepped SharedFormActions', async () => {
    for (const activeStep of ['plan', 'validity'] as const) {
      const view = mountForm({ activeStep })
      const markup = await renderForm(view.state, view.props)
      for (const step of ['plan', 'validity'] as const) {
        const tag = stepTag(markup, step)
        expect(tag).toContain(`data-testid="hr-insurance-plan-step-${step}"`)
        if (step === activeStep) expect(tag).not.toContain('display:none')
        else expect(tag).toContain('display:none')
      }
      if (activeStep === 'plan') {
        expect(markup).toContain('data-testid="hr-insurance-plan-cancel"')
        expect(markup).not.toContain('data-testid="hr-insurance-plan-prev"')
        expect(markup).toContain('data-testid="hr-insurance-plan-next"')
        expect(markup).not.toContain('data-testid="hr-insurance-plan-submit"')
      } else {
        expect(markup).toContain('data-testid="hr-insurance-plan-prev"')
        expect(markup).not.toContain('data-testid="hr-insurance-plan-next"')
        expect(markup).toContain('data-testid="hr-insurance-plan-submit"')
      }
      view.stop()
    }

    const full = mountForm({ plan: CREATED })
    const fullMarkup = await renderForm(full.state, full.props)
    expect(stepTag(fullMarkup, 'plan')).not.toContain('display:none')
    expect(stepTag(fullMarkup, 'validity')).not.toContain('display:none')
    expect(fullMarkup).not.toContain('data-testid="hr-insurance-plan-next"')
    expect(fullMarkup).toContain('data-testid="hr-insurance-plan-submit"')
    full.stop()
  })

  it('validates plan details independently of validity dates', () => {
    const view = mountForm({ activeStep: 'plan' })
    expect(typeof view.exposed.validateStep).toBe('function')
    expect(view.exposed.isPending).toBeDefined()

    expect(view.state.validateStep('plan')).toBe(false)
    expect(view.state.providerError).toBe('hrInsurance.form.providerRequired')
    expect(view.state.nameError).toBe('hrInsurance.form.nameRequired')
    expect(view.state.datesError).toBeUndefined()

    view.state.providerId = 1
    view.state.name = 'Gold'
    expect(view.state.validateStep('plan')).toBe(true)

    expect(view.state.validateStep('validity')).toBe(false)
    expect(view.state.datesError).toBe('hrInsurance.form.datesRequired')
    view.state.validFrom = '2026-06-01'
    view.state.validTo = '2026-05-01'
    expect(view.state.validateStep('validity')).toBe(false)
    expect(view.state.datesError).toBe('hrInsurance.form.datesOrder')

    view.state.validTo = '2026-12-31'
    expect(view.state.validateStep('validity')).toBe(true)
    view.stop()
  })

  it('emits next on plan submit and saves on validity submit', async () => {
    const view = mountForm({ activeStep: 'plan' })
    view.state.providerId = 1
    view.state.name = 'Gold'
    view.state.validFrom = '2026-01-01'
    view.state.validTo = '2026-12-31'

    await view.state.onFormSubmit()
    expect(view.create).not.toHaveBeenCalled()
    expect(view.emitted).toEqual([['next', undefined]])

    view.props.activeStep = 'validity'
    await view.state.onFormSubmit()
    expect(view.create).toHaveBeenCalledOnce()
    expect(view.emitted).toContainEqual(['saved', CREATED])
    view.stop()
  })

  it('maps server ApiError fields to their owning step and keeps general errors outside step containers', async () => {
    const planFailure = mountForm(
      { activeStep: 'validity' },
      async () => { throw new ApiError(422, 'invalid', 'اسم الخطة مستخدم', 'name') },
    )
    planFailure.state.providerId = 1
    planFailure.state.name = 'Gold'
    planFailure.state.validFrom = '2026-01-01'
    planFailure.state.validTo = '2026-12-31'
    await planFailure.state.submit()
    expect(planFailure.emitted).toEqual([['error-step', 'plan']])
    expect(planFailure.state.nameError).toBe('اسم الخطة مستخدم')
    planFailure.stop()

    const genericFailure = mountForm(
      { activeStep: 'validity' },
      async () => { throw new ApiError(503, 'unavailable', 'تعذر الحفظ') },
    )
    genericFailure.state.providerId = 1
    genericFailure.state.name = 'Gold'
    genericFailure.state.validFrom = '2026-01-01'
    genericFailure.state.validTo = '2026-12-31'
    await genericFailure.state.submit()
    expect(genericFailure.emitted).toEqual([])
    const markup = await renderForm(genericFailure.state, genericFailure.props)
    expect(markup.indexOf('data-testid="hr-insurance-plan-error"')).toBeLessThan(
      markup.indexOf('data-testid="hr-insurance-plan-step-plan"'),
    )
    genericFailure.stop()
  })
})
