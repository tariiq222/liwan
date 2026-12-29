import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../../composables/useApi'
import { saveErrorMessage } from '../../../../utils/formFeedback'

const filename = resolve(import.meta.dirname, '../PlanForm.vue')
const source = readFileSync(filename, 'utf8')
const descriptor = parse(source, { filename }).descriptor

type PlanStep = 'details' | 'steps'

function mountForm(
  props: { activeStep?: PlanStep; area?: 'onboarding' | 'offboarding'; namespace?: string; plan?: unknown } = {},
  createImpl?: (payload: unknown) => Promise<unknown>,
) {
  const script = compileScript(descriptor, { id: 'hr-lifecycle-plan-form' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  const code = ts.transpileModule(script, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  const create = vi.fn(createImpl ?? (async (payload: unknown) => ({ id: 12, ...(payload as object), active: true, department: null, steps: [] })))
  const update = vi.fn(async (input: unknown) => input)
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
    useAccess: () => ({ can: () => true }),
    useHrDepartments: () => ({ data: Vue.ref({ items: [{ id: 2, name: 'HR' }], total: 1 }) }),
    useCreateHrActivityPlan: () => ({ mutateAsync: create, isPending: Vue.ref(false) }),
    usePatchHrActivityPlan: () => ({ mutateAsync: update, isPending: Vue.ref(false) }),
    saveErrorMessage,
    ApiError,
    PersonPicker: {},
  }
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const reactiveProps = Vue.reactive({
    area: 'onboarding',
    namespace: 'hrOnboarding',
    backTo: '/hr/onboarding/plans',
    ...props,
  })
  const scope = Vue.effectScope()
  const state = Vue.proxyRefs(scope.run(() => component.setup(reactiveProps, {
    expose: (value?: Record<string, unknown>) => { if (value) Object.assign(exposed, value) },
    emit: (name: string, value: unknown) => { emitted.push([name, value]) },
  })))
  return { state, props: reactiveProps, exposed, create, update, emitted, stop: () => scope.stop() }
}

async function renderForm(state: Record<string, unknown>, props: Record<string, unknown>) {
  const compiled = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: 'hr-lifecycle-plan-form',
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
  markup.match(new RegExp(`<div[^>]*data-testid="hr-lifecycle-plan-step-${step}"[^>]*>`))?.[0] ?? ''

describe('hr/lifecycle/PlanForm', () => {
  it('shows only the active step via v-show and renders stepped SharedFormActions', async () => {
    for (const activeStep of ['details', 'steps'] as const) {
      const view = mountForm({ activeStep })
      const markup = await renderForm(view.state, view.props)
      for (const step of ['details', 'steps'] as const) {
        const tag = stepTag(markup, step)
        expect(tag).toContain(`data-testid="hr-lifecycle-plan-step-${step}"`)
        if (step === activeStep) expect(tag).not.toContain('display:none')
        else expect(tag).toContain('display:none')
      }
      if (activeStep === 'details') {
        expect(markup).toContain('data-testid="hr-lifecycle-plan-cancel"')
        expect(markup).not.toContain('data-testid="hr-lifecycle-plan-prev"')
        expect(markup).toContain('data-testid="hr-lifecycle-plan-next"')
        expect(markup).not.toContain('data-testid="hr-lifecycle-plan-submit"')
      } else {
        expect(markup).toContain('data-testid="hr-lifecycle-plan-prev"')
        expect(markup).not.toContain('data-testid="hr-lifecycle-plan-next"')
        expect(markup).toContain('data-testid="hr-lifecycle-plan-submit"')
      }
      view.stop()
    }

    const full = mountForm()
    const fullMarkup = await renderForm(full.state, full.props)
    expect(stepTag(fullMarkup, 'details')).not.toContain('display:none')
    expect(stepTag(fullMarkup, 'steps')).not.toContain('display:none')
    expect(fullMarkup).not.toContain('data-testid="hr-lifecycle-plan-next"')
    expect(fullMarkup).toContain('data-testid="hr-lifecycle-plan-submit"')
    full.stop()
  })

  it('validates details and steps independently and exposes validateStep and isPending', () => {
    const view = mountForm({ activeStep: 'details' })
    expect(typeof view.exposed.validateStep).toBe('function')
    expect(view.exposed.isPending).toBeDefined()

    expect(view.state.validateStep('details')).toBe(false)
    expect(view.state.fieldError('name')).toBe('hrOnboarding.form.name')
    expect(view.state.fieldError('steps')).toBeUndefined()

    view.state.name = 'خطة الاستقبال'
    expect(view.state.validateStep('details')).toBe(true)
    expect(view.state.fieldError('name')).toBeUndefined()

    view.state.steps = []
    expect(view.state.validateStep('steps')).toBe(false)
    expect(view.state.fieldError('steps')).toBe('hrOnboarding.form.stepsRequired')
    view.state.addStep()
    expect(view.state.validateStep('steps')).toBe(true)
    view.stop()
  })

  it('emits next on details submit and creates on steps submit', async () => {
    const view = mountForm({ activeStep: 'details' })
    view.state.name = 'خطة التهيئة'
    view.state.steps[0].summary = 'تسليم الجهاز'

    await view.state.onFormSubmit()
    expect(view.create).not.toHaveBeenCalled()
    expect(view.emitted).toEqual([['next', undefined]])

    view.props.activeStep = 'steps'
    await view.state.onFormSubmit()
    expect(view.create).toHaveBeenCalledOnce()
    expect(view.emitted).toContainEqual(['saved', expect.objectContaining({ id: 12 })])
    view.stop()
  })

  it('maps server ApiError fields to their owning step and keeps the alert outside step blocks', async () => {
    const detailsCase = mountForm(
      { activeStep: 'steps' },
      async () => { throw new ApiError(422, 'invalid', 'اسم الخطة مكرر', 'name') },
    )
    detailsCase.state.name = 'خطة مكررة'
    await detailsCase.state.submit()
    expect(detailsCase.emitted).toEqual([['error-step', 'details']])
    expect(detailsCase.state.fieldError('name')).toBe('اسم الخطة مكرر')

    const alertMarkup = await renderForm(detailsCase.state, detailsCase.props)
    expect(alertMarkup.indexOf('data-testid="hr-lifecycle-plan-error"')).toBeLessThan(
      alertMarkup.indexOf('data-testid="hr-lifecycle-plan-step-details"'),
    )
    detailsCase.stop()

    for (const serverField of ['steps.0.summary', 'steps[0]', 'summary']) {
      const stepsCase = mountForm(
        { activeStep: 'steps' },
        async () => { throw new ApiError(422, 'invalid', 'وصف الخطوة مطلوب', serverField) },
      )
      stepsCase.state.name = 'خطة صالحة'
      await stepsCase.state.submit()
      expect(stepsCase.emitted, serverField).toEqual([['error-step', 'steps']])
      stepsCase.stop()
    }
  })
})
