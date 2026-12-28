import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import { OperationProcessSchema } from '@liwan/contracts'
import { OperationStageApprovalModeSchema } from '@liwan/contracts'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import * as forms from '../../../composables/operations/forms'
import { joinList } from '../../../utils/listFormat'

const filename = resolve(import.meta.dirname, '../ProcessForm.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const script = compileScript(descriptor, { id: 'operation-process-form' }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
const js = ts.transpileModule(script, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const original = OperationProcessSchema.parse({ id: 3, purpose: 'work', stage_approval_mode: 'per_stage', name: 'Original', description: '', execution_kind: 'approval', state: 'draft', revision: 4, steps: [{ name: 'Manager review', reviewer_ids: [7], reviewers: [{ id: 7, user_id: 7, name: 'Manager' }], ineligible_reviewer_ids: [], resolver: null, resolver_label: null }] })
const latest = OperationProcessSchema.parse({ ...original, purpose: 'employee', stage_approval_mode: 'single', name: 'Server changed', description: 'Latest description', revision: 9, steps: [{ name: 'New review', reviewer_ids: [8], reviewers: [{ id: 8, user_id: 8, name: 'Reviewer' }], ineligible_reviewer_ids: [], resolver: null, resolver_label: null }] })

let resolvers: { items: { key: string; label: string }[]; total: number } = { items: [], total: 0 }

function form(conflict = true, process: typeof original | null = original, activeStep?: 'details' | 'stages', saveImpl?: (body: unknown) => Promise<unknown>) {
  const scope = Vue.effectScope()
  const bodies: unknown[] = []
  const emitted: Array<[string, unknown]> = []
  const exposed: Record<string, unknown> = {}
  const props = Vue.reactive({
    process: process ?? undefined,
    disabled: false,
    backTo: '/settings/apps/operations/processes',
    activeStep,
    refresh: async () => latest,
    save: saveImpl ?? (async (body: unknown) => { bodies.push(body); if (conflict) throw { status: 409 }; return { ...original, revision: 5 } }),
  })
  const bindings = { OperationStageApprovalModeSchema, _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref, nextTick: Vue.nextTick, ...forms, joinList, useI18n: () => ({ t: (key: string) => key, te: () => true }), useHydrated: () => Vue.ref(true), useOperationExecutionKinds: () => ({ data: Vue.ref({ items: ['approval', 'pmo_completion'], total: 2 }), error: Vue.ref(null), isPending: Vue.ref(false) }), useOperationReviewerResolvers: () => ({ data: Vue.ref(resolvers) }) }
  const component = new Function(...Object.keys(bindings), js)(...Object.values(bindings))
  const state = scope.run(() => component.setup(props, {
    expose: (value?: Record<string, unknown>) => { if (value) Object.assign(exposed, value) },
    emit: (name: string, value: unknown) => { emitted.push([name, value]) },
  }))
  return { state, props, bodies, emitted, exposed, stop: () => scope.stop() }
}

describe('operation process form baseline', () => {
  it('preserves a dirty draft and its revision until latest fields are explicitly accepted', async () => {
    const f = form()
    f.state.name.value = 'Local draft'
    f.props.process = latest
    await Vue.nextTick()
    expect(f.state.name.value).toBe('Local draft')
    expect(f.state.steps.value[0].reviewer_ids).toEqual([7])
    await f.state.submit()
    expect(f.bodies[0]).toEqual({ name: 'Local draft', description: '', purpose: 'work', stage_approval_mode: 'per_stage', execution_kind: 'approval', steps: [{ name: 'Manager review', reviewer_ids: [7], resolver: null }], revision: 4 })
    expect(f.state.dirty.value).toBe(true)
    await f.state.requestReload()
    expect(f.state.reloadRequested.value).toBe(true)
    expect(f.state.name.value).toBe('Local draft')
    await f.state.reload() // The inline confirmation accepts replacing the draft.
    expect(f.state.reloadRequested.value).toBe(false)
    expect(f.state.name.value).toBe('Server changed')
    expect(f.state.steps.value[0].reviewer_ids).toEqual([8])
    expect(f.state.purpose.value).toBe('employee')
    expect(f.state.stageApprovalMode.value).toBe('single')
    expect(f.state.dirty.value).toBe(false)
    await f.state.submit()
    expect(f.bodies[1]).toEqual({ name: 'Server changed', description: 'Latest description', purpose: 'employee', stage_approval_mode: 'single', execution_kind: 'approval', steps: [{ name: 'New review', reviewer_ids: [8], resolver: null }], revision: 9 })
    f.stop()
  })
  it('accepts the new revision after a successful save', async () => {
    const f = form(false)
    f.state.name.value = 'Saved draft'
    await f.state.submit()
    expect(f.state.dirty.value).toBe(false)
    f.state.name.value = 'Second draft'
    await f.state.submit()
    expect(f.bodies[1]).toMatchObject({ name: 'Second draft', revision: 5 })
    f.stop()
  })

  it('marks a chosen reviewer who lacks the review capability, and clears the mark when the server no longer reports one', async () => {
    const f = form(false)
    expect(f.state.ineligibleHint(f.state.steps.value[0])).toBeUndefined()
    f.state.ineligibleIds.value = new Set([7])
    expect(f.state.ineligibleHint(f.state.steps.value[0])).toBe('operations.ineligibleReviewers')
    f.state.steps.value[0].reviewer_ids = []
    expect(f.state.ineligibleHint(f.state.steps.value[0])).toBeUndefined()
    f.stop()
  })

  it('lets a stage hand its reviewers to a server resolver and saves it with no named users', async () => {
    resolvers = { items: [{ key: 'hr_leave_approver', label: 'Direct manager' }], total: 1 }
    const f = form(false)
    expect(f.state.showSource(f.state.steps.value[0])).toBe(true)
    expect(f.state.sourceItems(f.state.steps.value[0]).map((item: { value: string }) => item.value)).toEqual(['named', 'hr_leave_approver'])
    f.state.setSource(0, 'hr_leave_approver')
    f.state.steps.value[0].reviewer_ids = []
    await f.state.submit()
    expect(f.state.errors.value).toEqual({})
    expect(f.bodies[0]).toMatchObject({ steps: [{ name: 'Manager review', reviewer_ids: [], resolver: 'hr_leave_approver' }] })
    resolvers = { items: [], total: 0 }
    f.stop()
  })
  it('requires named users only for a named stage and keeps a seeded resolver on save', async () => {
    const seeded = OperationProcessSchema.parse({ ...original, execution_kind: 'hr_leave', steps: [{ name: 'Direct manager', reviewer_ids: [], reviewers: [], ineligible_reviewer_ids: [], resolver: 'hr_leave_approver', resolver_label: 'Direct manager' }, { name: 'Named', reviewer_ids: [7], reviewers: [{ id: 7, user_id: 7, name: 'Manager' }], ineligible_reviewer_ids: [], resolver: null, resolver_label: null }] })
    const f = form(false, seeded)
    expect(f.state.showSource(f.state.steps.value[0])).toBe(true)
    expect(f.state.sourceItems(f.state.steps.value[0]).map((item: { value: string; label: string }) => [item.value, item.label])).toEqual([['named', 'operations.namedReviewers'], ['hr_leave_approver', 'Direct manager']])
    f.state.steps.value[1].reviewer_ids = []
    await f.state.submit()
    expect(f.state.errors.value).toEqual({ 'steps.1.reviewer_ids': 'reviewersRequired' })
    expect(f.bodies).toHaveLength(0)
    f.state.steps.value[1].reviewer_ids = [7]
    await f.state.submit()
    expect(f.bodies[0]).toMatchObject({ execution_kind: 'hr_leave', steps: [{ name: 'Direct manager', reviewer_ids: [], resolver: 'hr_leave_approver' }, { name: 'Named', reviewer_ids: [7], resolver: null }] })
    f.stop()
  })
})

describe('a disabled operation process form', () => {
  it('keeps its Cancel button available while the fields and submit are disabled', () => {
    const template = descriptor.template!.content
    expect(template).toContain(`:to="backTo" :disabled="!hydrated || pending" :label="t('operations.cancel')"`)
    expect(template).toContain(':disabled="disabled || kindUnavailable"')
    const f = form()
    f.props.disabled = true
    expect(f.state.disabled.value).toBe(true)
    expect(f.state.pending.value).toBe(false)
    f.stop()
  })
})

describe('operation process form stepped mode', () => {
  async function renderForm(state: Record<string, unknown>, props: Record<string, unknown>) {
    const compiled = compileTemplate({
      source: descriptor.template!.content,
      filename,
      id: 'operation-process-form',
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

  const stepTag = (markup: string, step: 'details' | 'stages') =>
    markup.match(new RegExp(`<div[^>]*data-testid="operations-process-step-${step}"[^>]*>`))?.[0] ?? ''

  it('toggles steps with v-show and renders stepped SharedFormActions without changing edit mode', async () => {
    for (const activeStep of ['details', 'stages'] as const) {
      const f = form(false, null, activeStep)
      const markup = await renderForm(f.state, f.props)
      for (const step of ['details', 'stages'] as const) {
        const tag = stepTag(markup, step)
        if (step === activeStep) expect(tag).not.toContain('display:none')
        else expect(tag).toContain('display:none')
      }
      if (activeStep === 'details') {
        expect(markup).toContain('data-testid="operations-process-next"')
        expect(markup).not.toContain('data-testid="operations-process-prev"')
        expect(markup).not.toContain('data-testid="operations-process-submit"')
      } else {
        expect(markup).toContain('data-testid="operations-process-prev"')
        expect(markup).not.toContain('data-testid="operations-process-next"')
        expect(markup).toContain('data-testid="operations-process-submit"')
      }
      f.stop()
    }

    const full = form(false, original)
    const fullMarkup = await renderForm(full.state, full.props)
    expect(stepTag(fullMarkup, 'details')).not.toContain('display:none')
    expect(stepTag(fullMarkup, 'stages')).not.toContain('display:none')
    expect(fullMarkup).not.toContain('data-testid="operations-process-next"')
    expect(fullMarkup).toContain('data-testid="operations-process-submit"')
    full.stop()
  })

  it('validates details and stages independently, advances on enter, and maps server field errors', async () => {
    const f = form(false, null, 'details')
    expect(typeof f.exposed.validateStep).toBe('function')
    expect(f.exposed.isPending).toBeDefined()

    expect(f.state.validateStep('details')).toBe(false)
    expect(f.state.fieldError('name')).toBe('operations.errors.required')
    expect(f.state.fieldError('steps.0.name')).toBeUndefined()

    f.state.name.value = 'إجراء شراء'
    expect(f.state.validateStep('details')).toBe(true)

    await f.state.onFormSubmit()
    expect(f.bodies).toHaveLength(0)
    expect(f.emitted).toEqual([['next', undefined]])

    f.props.activeStep = 'stages'
    expect(f.state.validateStep('stages')).toBe(false)
    expect(f.state.fieldError('steps.0.name')).toBe('operations.errors.required')
    expect(f.state.fieldError('steps.0.reviewer_ids')).toBe('operations.errors.reviewersRequired')

    f.state.steps.value[0].name = 'مراجعة المدير'
    f.state.steps.value[0].reviewer_ids = [7]
    expect(f.state.validateStep('stages')).toBe(true)

    await f.state.onFormSubmit()
    expect(f.bodies).toHaveLength(1)
    expect(f.emitted).toContainEqual(['saved', expect.objectContaining({ revision: 5 })])
    f.stop()

    const detailsFail = form(false, null, 'stages', async () => { throw { field: 'name', message: 'الاسم مستخدم' } })
    detailsFail.state.name.value = 'إجراء مكرر'
    detailsFail.state.steps.value[0].name = 'مراجعة'
    detailsFail.state.steps.value[0].reviewer_ids = [7]
    await detailsFail.state.submit()
    expect(detailsFail.emitted).toEqual([['error-step', 'details']])
    expect(detailsFail.state.fieldError('name')).toBe('الاسم مستخدم')
    detailsFail.stop()
  })
})
