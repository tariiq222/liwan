import type { ProjectDetail } from '@liwan/contracts'
import type { ObjectiveDraft, DeliverableDraft } from '@/utils/projectCharter'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { createSSRApp, defineComponent, h, type RenderFunction } from 'vue'
import { describe, expect, it } from 'vitest'
import { vueBindings } from '../../../../../tests/vueBindings'
import { ApiError } from '../../../../composables/useApi'
import * as projectCharter from '../../../../utils/projectCharter'
import * as charterSteps from '../../../../utils/charterSteps'

const here = dirname(fileURLToPath(import.meta.url))
const formFilename = resolve(here, '../ProjectCharterForm.vue')
const fieldsFilename = resolve(here, '../ProjectCharterFields.vue')
const rowsFilename = resolve(here, '../ProjectCharterRows.vue')
const displayFilename = resolve(here, '../ProjectCharterDisplay.vue')

const Passthrough = defineComponent({
  inheritAttrs: false,
  setup(_, { slots, attrs }) {
    return () => h('div', attrs, slots.default?.())
  },
})

function compileSfcTemplate(filename: string) {
  const source = readFileSync(filename, 'utf8')
  const parsed = parse(source, { filename })
  if (!parsed.descriptor.template) throw new Error(`no template in ${filename}`)
  const compiled = compileTemplate({
    source: parsed.descriptor.template.content,
    filename,
    id: 'charter-test',
    compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] },
  })
  if (compiled.errors.length) throw compiled.errors[0]
  const runnableCode = ts.transpileModule(compiled.code, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
  }).outputText
  return new Function('Vue', runnableCode)(Vue) as RenderFunction
}

import { CHARTER_FIELD_KEYS, type CharterFieldKey } from '../../../../utils/projectCharter'
import { CHARTER_STEP_FIELDS, charterStepsForType } from '../../../../utils/charterSteps'

async function renderFields(fields: readonly CharterFieldKey[] = CHARTER_FIELD_KEYS) {
  const render = compileSfcTemplate(fieldsFilename)
  const visible = new Set<string>(fields)
  const component = defineComponent({
    setup: () => ({
      show: (field: string) => visible.has(field),
      typeStepLabels: ['justification'],
      draft: {
        name: 'Portal', description: '', userId: null, managerName: null, dateStart: null, dateEnd: null,
        typeId: 3, typeName: 'Technical', owningUnitId: 4, owningUnitName: 'PMO', sponsorId: 8, sponsorName: 'Noura',
        authority: 'Board', rationale: 'Why now', objectives: [{ key: 'o1', goal: 'Launch', metric: '', target: '', persisted: true }],
        benefits: 'Faster service', scope: 'Web app', exclusions: 'Mobile app', highLevelRequirements: 'SSO',
        deliverables: [{ key: 'd1', name: 'Legacy output', description: '', acceptance: 'Signed off', persisted: true }],
        success: 'Stable launch', budgetState: 'unknown', amountInput: '', currencyLabel: 'SAR', code: 'PRJ-1', priority: null,
        assumptions: '', constraints: '', closure: '', charterState: 'draft', typeSteps: ['justification'],
      },
      readonly: false,
      disabled: false,
      fieldErrors: {},
      requireManager: false,
      requireEndDate: false,
      controlsDisabled: false,
      hydrated: true,
      canManageSettings: false,
      typeOpen: false,
      unitOpen: false,
      typeQuery: '',
      typeItems: [],
      typeMenuItems: [],
      typesPending: false,
      typesHasMore: false,
      unitQuery: '',
      unitItems: [],
      unitMenuItems: [],
      unitsPending: false,
      unitsHasMore: false,
      startLabel: 'Not set',
      endLabel: 'Not set',
      descriptionLooksHtml: false,
      readonlyDescription: '',
      t: (key: string) => key,
      helpLabel: (key: string) => key,
      catalogSettingsPath: () => '#',
      onManagerResolve: () => {},
      onSponsorResolve: () => {},
      onTypeSelect: () => {},
      onUnitSelect: () => {},
      onBudgetState: () => {},
      loadMoreTypes: () => {},
      loadMoreUnits: () => {},
      PROJECT_PRIORITIES: ['low', 'normal', 'high', 'critical'],
    }),
    render,
  })
  const app = createSSRApp({ render: () => h(component) })
  for (const name of [
    'UInput', 'UTextarea', 'ProjectFieldHelp', 'UButton', 'USelectMenu', 'USelect', 'SharedDateField', 'NuxtLink',
    'UFormField', 'SharedPersonPicker', 'SharedRichText', 'SharedSubCard',
  ]) app.component(name, Passthrough)
  app.component('ProjectCharterRows', defineComponent({ setup: () => () => h('div', { 'data-testid': 'charter-field-deliverables' }) }))
  return renderToString(app)
}

async function renderRows() {
  const render = compileSfcTemplate(rowsFilename)
  const component = defineComponent({
    setup: () => ({
      draft: {
        deliverables: [{ key: 'd1', name: 'Legacy output', description: '', acceptance: 'Signed off', persisted: true }],
      },
      readonly: false,
      disabled: false,
      pendingRemove: null,
      t: (key: string) => key,
      helpLabel: (key: string) => key,
      requestRemove: () => {},
      addDeliverable: () => {},
      removeRow: () => {},
    }),
    render,
  })
  const app = createSSRApp({ render: () => h(component) })
  for (const name of ['UInput', 'UTextarea', 'ProjectFieldHelp', 'UButton', 'UFormField', 'SharedSubCard', 'SharedInlineConfirm']) app.component(name, Passthrough)
  return renderToString(app)
}

async function renderDisplay(options: { legacy?: boolean; loading?: boolean; error?: boolean } = {}) {
  const render = compileSfcTemplate(displayFilename)
  const component = defineComponent({
    setup: () => {
      const draft = {
        name: 'Portal', description: '', managerName: 'Sara', dateStart: null, dateEnd: null, code: 'PRJ-1',
        typeName: options.legacy ? 'Technical' : null, owningUnitName: null, sponsorName: options.legacy ? 'Noura' : null, authority: '', rationale: 'Why now',
        objectives: [] as ObjectiveDraft[], benefits: '', scope: 'Web app', exclusions: '', highLevelRequirements: '', deliverables: [] as DeliverableDraft[], success: '',
        budgetState: 'unknown', amountInput: '', currencyLabel: null, priority: null, assumptions: '', constraints: '', closure: '',
        charterState: 'draft', typeSteps: null,
      }
      const visibleObjectives = draft.objectives.filter(row => row.goal.trim() || row.metric.trim() || row.target.trim())
      const legacyDeliverables = draft.deliverables.filter(row => row.name.trim() || row.description.trim() || row.acceptance.trim())
      const hasLegacyDetails = Boolean(options.legacy || legacyDeliverables.length)
      return {
        draft,
        tools:{planning:{enabled:true},finance:{enabled:true}},
        visibleObjectives,
        legacyDeliverables,
        hasLegacyDetails,
        milestones: [{ id: 4, name: 'Discovery', deliverables: [{ name: 'Brief', done: true }] }],
        milestoneOutputs: [{ milestoneId: 4, milestoneName: 'Discovery', name: 'Brief', done: true }],
        milestonesLoading: !!options.loading,
        milestonesError: options.error ? new Error('failed') : undefined,
        milestonesReady: !options.loading && !options.error,
        t: (key: string) => key,
        locale: 'en',
        display: (value: string | null | undefined) => value?.trim() || 'Not set',
        date: () => 'Not set',
        budgetAmount: () => 'Unknown',
        printCharter: () => {},
        emit: () => {},
      }
    },
    render,
  })
  const app = createSSRApp({ render: () => h(component) })
  app.component('UCard', defineComponent({
    inheritAttrs: false,
    setup(_, { slots, attrs }) {
      return () => h('div', attrs, [slots.header?.(), slots.default?.()])
    },
  }))
  app.component('SharedRecordSection', defineComponent({
    inheritAttrs: false,
    setup(_, { slots, attrs }) {
      return () => h('section', attrs, [slots.actions?.(), slots.default?.()])
    },
  }))
  app.component('UAlert', Passthrough)
  app.component('SharedRichText', Passthrough)
  app.component('SharedSubCard', Passthrough)
  app.component('UButton', Passthrough)
  app.component('UCheckbox', Passthrough)
  // The real collapsible mounts its content only when opened; the stub renders both so the test can read the closed content.
  app.component('UCollapsible', defineComponent({
    inheritAttrs: false,
    setup(_, { slots, attrs }) {
      return () => h('div', attrs, [slots.default?.(), slots.content?.()])
    },
  }))
  return renderToString(app)
}

describe('charter wizard steps', () => {
  it('renders only the fields of the basics step', async () => {
    const html = await renderFields(CHARTER_STEP_FIELDS.basics)
    for (const key of ['name', 'code', 'description', 'type', 'owning_unit', 'manager', 'sponsor']) {
      expect(html, key).toContain(`data-testid="charter-field-${key}"`)
    }
    expect(html).toContain('data-testid="charter-type-steps"')
    for (const key of ['rationale', 'objectives', 'scope', 'deliverables', 'date_end', 'budget_state', 'closure']) {
      expect(html, key).not.toContain(`data-testid="charter-field-${key}"`)
    }
  })

  it('renders the justification and scope steps with their child rows', async () => {
    const justification = await renderFields(CHARTER_STEP_FIELDS.justification)
    expect(justification).toContain('data-testid="charter-field-authority"')
    expect(justification).toContain('data-testid="charter-field-rationale"')
    expect(justification).not.toContain('data-testid="charter-field-objectives"')
    expect(justification).toContain('data-testid="charter-field-benefits"')
    expect(justification).not.toContain('data-testid="charter-field-deliverables"')
    expect(justification).not.toContain('data-testid="charter-field-name"')
    const scope = await renderFields(CHARTER_STEP_FIELDS.scope)
    expect(scope).toContain('data-testid="charter-field-scope"')
    expect(scope).toContain('data-testid="charter-field-exclusions"')
    expect(scope).toContain('data-testid="charter-field-high_level_requirements"')
    expect(scope).toContain('data-testid="charter-field-deliverables"')
    expect(scope).not.toContain('data-testid="charter-field-success"')
    expect(scope).not.toContain('data-testid="charter-field-objectives"')
  })

  it('renders schedule, budget and risks as separate steps', async () => {
    const schedule = await renderFields(CHARTER_STEP_FIELDS.schedule)
    expect(schedule).toContain('data-testid="charter-field-date_start"')
    expect(schedule).toContain('data-testid="charter-field-date_end"')
    expect(schedule).toContain('data-testid="charter-field-priority"')
    expect(schedule).not.toContain('data-testid="charter-field-amount"')
    const budget = await renderFields(CHARTER_STEP_FIELDS.budget)
    expect(budget).toContain('data-testid="charter-field-budget_state"')
    expect(budget).toContain('data-testid="charter-field-amount"')
    expect(budget).toContain('data-testid="charter-field-currency"')
    expect(budget).not.toContain('data-testid="charter-field-date_end"')
    const risks = await renderFields(CHARTER_STEP_FIELDS.risks)
    expect(risks).toContain('data-testid="charter-field-assumptions"')
    expect(risks).toContain('data-testid="charter-field-constraints"')
    expect(risks).toContain('data-testid="charter-field-closure"')
    expect(risks).not.toContain('data-testid="charter-field-budget_state"')
  })

  it('renders every commercial field when no step filter is given', async () => {
    const html = await renderFields()
    for (const key of CHARTER_FIELD_KEYS) {
      if (key === 'acceptance') continue // lives inside the deliverable rows stub
      expect(html, key).toContain(`data-testid="charter-field-${key}"`)
    }
  })

  it('walks the steps the chosen classification configures, framed by basics and review', () => {
    expect(charterStepsForType(null)).toEqual(['basics', 'justification', 'scope', 'schedule', 'budget', 'risks', 'review'])
    expect(charterStepsForType(['justification', 'scope', 'schedule'])).toEqual(['basics', 'justification', 'scope', 'schedule', 'review'])
    expect(charterStepsForType([])).toEqual(['basics', 'review'])
  })
})

type CapturedStepperItem = {
  value: string
  title: string
  disabled: boolean
  stepNumber: number
  completed: boolean
  ui?: { trigger?: string }
}

function makeProject(): ProjectDetail {
  return {
    id: 7,
    name: 'Portal',
    status: null,
    progress: 0,
    task_count: 0,
    closed_task_count: 0,
    active: true,
    can_manage: true,
    allowed_actions: ['read', 'write', 'archive'],
    stages: [],
    charter_state: 'draft',
    phase: 'initiating',
    phase_state: { current: 'initiating', next: 'planning', previous: null, next_checks: [] },
    change_control_mode: 'optional',
    description_html: '',
    manager: null,
    privacy_visibility: 'employees',
    date_start: '2030-01-01',
    date_end: null,
    tags: [],
    followers_count: 0,
    milestone_count: 0,
    allow_task_dependencies: false,
    completion_approval: 'none',
    completion_approver: null,
    objectives: [],
    success_criteria: '',
    tools: {
      planning: { policy: 'optional', enabled: true, can_toggle: true },
      governance: { policy: 'optional', enabled: true, can_toggle: true },
      finance: { policy: 'optional', enabled: true, can_toggle: true },
    },
    can_read_finance: true,
    updated_at: 'v1',
    charter: {
      code: null,
      type: null,
      owning_unit: null,
      sponsor: null,
      authority: '',
      rationale: '',
      benefits: '',
      scope: '',
      exclusions: '',
      high_level_requirements: '',
      deliverables: [],
      budget_state: 'unknown',
      amount: null,
      currency: { id: 1, name: 'SAR', symbol: 'ر.س', decimal_places: 2 },
      priority: null,
      assumptions: '',
      constraints: '',
      closure: '',
      state: 'draft',
      approval_required: false,
      can_review: false,
      submitted_by: null,
      submitted_at: null,
      approved_by: null,
      approved_at: null,
      return_note: '',
    },
  }
}

async function renderCharterForm(query: Record<string, string> = {}) {
  let capturedItems: CapturedStepperItem[] = []
  let capturedUi: Record<string, string> | undefined
  let capturedLinear: boolean | undefined

  const UIconStub = defineComponent({
    inheritAttrs: false,
    props: { name: String },
    setup(props, { attrs }) {
      return () => h('span', { ...attrs, 'data-icon': props.name })
    },
  })

  const UStepperStub = defineComponent({
    inheritAttrs: false,
    props: {
      modelValue: [String, Number],
      items: Array,
      linear: Boolean,
      disabled: Boolean,
      size: String,
      ui: Object,
    },
    setup(props, { attrs, slots }) {
      return () => {
        const items = (props.items ?? []) as CapturedStepperItem[]
        capturedItems = items
        capturedUi = props.ui as Record<string, string> | undefined
        capturedLinear = props.linear
        return h('div', {
          ...attrs,
          'data-model-value': props.modelValue,
          'data-linear': String(props.linear),
          'data-disabled': String(props.disabled),
        }, items.map(item => h('button', {
          type: 'button',
          'data-step-value': item.value,
          'data-step-completed': String(item.completed),
          'data-trigger-class': item.ui?.trigger ?? '',
          disabled: item.disabled || undefined,
        }, [slots.indicator?.({ item }), item.title])))
      }
    },
  })

  const descriptor = parse(readFileSync(formFilename, 'utf8'), { filename: formFilename }).descriptor
  const compiled = compileScript(descriptor, { id: 'charter-form-stepper-test', inlineTemplate: true }).content
  const code = ts.transpileModule(compiled, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
  }).outputText
  const stubbedVue = {
    ...vueBindings,
    resolveComponent: (name: string) => {
      if (name === 'UStepper') return UStepperStub
      if (name === 'UIcon') return UIconStub
      return Passthrough
    },
  }
  const detail = makeProject()
  const pending = { mutateAsync: async () => ({}), isPending: Vue.ref(false) }
  const modules: Record<string, unknown> = {
    '@/composables/useApi': { ApiError },
    '@/composables/useProjects': {
      isStaleProjectWrite: () => false,
      useCharterTransition: () => pending,
      useUpdateProject: () => pending,
      useProject: () => ({ data: Vue.ref(detail), isFetching: Vue.ref(false) }),
    },
    '@/utils/projectCharter': projectCharter,
    '@/utils/charterSteps': charterSteps,
    '@/components/pmo/projects/ProjectCharterFields.vue': { __esModule: true, default: Passthrough },
    '@/components/pmo/projects/ProjectCharterDisplay.vue': { __esModule: true, default: Passthrough },
  }
  const require = (specifier: string): unknown => {
    if (specifier === 'vue') return stubbedVue
    if (specifier in modules) return modules[specifier]
    throw new Error(`ProjectCharterForm imports ${specifier}; stub it in the test`)
  }
  const autoImports: Record<string, unknown> = {
    ref: Vue.ref,
    computed: Vue.computed,
    watch: Vue.watch,
    useI18n: () => ({ t: (key: string) => key }),
    useHydrated: () => Vue.ref(true),
    useMe: () => ({ me: Vue.ref({ id: 1 }) }),
    useRoute: () => ({ params: { id: '7' }, query, path: '/projects/7/charter' }),
    useRouter: () => ({ push: () => {}, replace: () => {} }),
  }
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', ...Object.keys(autoImports), code)(require, exports, ...Object.values(autoImports))
  const html = await renderToString(createSSRApp(exports.default!, { project: detail }))
  return { html, items: capturedItems, ui: capturedUi, linear: capturedLinear }
}

describe('charter wizard stepper', () => {
  it('renders unified stepper shell, desktop titles, and numbered indicators on the first step', async () => {
    const { html, items, ui, linear } = await renderCharterForm()
    expect(html).toContain('data-testid="charter-stepper"')
    expect(html).toContain('class="liwan-stepper"')
    expect(html).toContain('data-testid="charter-step-position"')
    expect(html).toContain('aria-live="polite"')
    expect(linear).toBe(false)
    expect(ui).toEqual({ title: 'max-md:sr-only', description: 'sr-only', root: '[&>[role=status]]:hidden' })
    expect(items.map(item => ({ value: item.value, stepNumber: item.stepNumber, completed: item.completed, disabled: item.disabled }))).toEqual([
      { value: 'basics', stepNumber: 1, completed: false, disabled: false },
      { value: 'justification', stepNumber: 2, completed: false, disabled: true },
      { value: 'scope', stepNumber: 3, completed: false, disabled: true },
      { value: 'schedule', stepNumber: 4, completed: false, disabled: true },
      { value: 'budget', stepNumber: 5, completed: false, disabled: true },
      { value: 'risks', stepNumber: 6, completed: false, disabled: true },
      { value: 'review', stepNumber: 7, completed: false, disabled: true },
    ])
    expect(html).not.toContain('data-icon="i-lucide-check"')
    expect(html).toContain('<span>1</span>')
  })

  it('marks earlier steps completed with check icons and soft success trigger styling', async () => {
    const { html, items } = await renderCharterForm({ step: 'scope' })
    const step = (value: string): CapturedStepperItem => {
      const found = items.find(item => item.value === value)
      if (!found) throw new Error(`missing stepper item ${value}`)
      return found
    }
    expect(step('basics').completed).toBe(true)
    expect(step('basics').disabled).toBe(false)
    expect(step('basics').ui?.trigger).toContain('bg-status-success-soft')
    expect(step('justification').completed).toBe(true)
    expect(step('justification').disabled).toBe(false)
    expect(step('justification').ui?.trigger).toContain('bg-status-success-soft')
    expect(step('scope').completed).toBe(false)
    expect(step('scope').disabled).toBe(false)
    expect(step('scope').ui).toBeUndefined()
    expect(step('schedule').completed).toBe(false)
    expect(step('schedule').disabled).toBe(true)
    expect(html.match(/data-icon="i-lucide-check"/g)).toHaveLength(2)
    expect(html).toContain('<span>3</span>')
    expect(html).not.toContain('<span>1</span>')
    expect(html).not.toContain('<span>2</span>')
  })
})

describe('project charter document', () => {
  it('renders milestone checklist outputs and exposes a print action', async () => {
    const html = await renderDisplay()
    expect(html).toContain('Brief')
    expect(html).toContain('Discovery')
    expect(html).toContain('project-charter-print')
    expect(html).toContain('aria-label="Brief"')
    expect(html).not.toMatch(/approval|signature/i)
  })

  it('keeps populated historical advanced fields in expandable legacy details only', async () => {
    const compactHtml = await renderDisplay()
    const legacyHtml = await renderDisplay({ legacy: true })
    expect(compactHtml).not.toContain('projects.charter.legacyDetails')
    expect(legacyHtml).toContain('projects.charter.legacyDetails')
    expect(legacyHtml).toContain('Technical')
    expect(legacyHtml).toContain('Noura')
  })

  it('shows milestone failures and prevents printing while milestone data is unavailable', async () => {
    const loadingHtml = await renderDisplay({ loading: true })
    const errorHtml = await renderDisplay({ error: true })
    expect(loadingHtml).toContain('data-testid="charter-milestones-loading"')
    expect(loadingHtml).toMatch(/data-testid="project-charter-print"[^>]*disabled/)
    expect(errorHtml).toContain('data-testid="charter-milestones-error"')
    expect(errorHtml).toMatch(/data-testid="project-charter-print"[^>]*disabled/)
  })
})

describe('charter rows', () => {
  it('renders only the deliverables section on the scope step', async () => {
    const html = await renderRows()
    expect(html).not.toContain('data-testid="charter-field-objectives"')
    expect(html).toContain('data-testid="charter-field-deliverables"')
    expect(html).toContain('data-testid="charter-field-acceptance"')
  })
})
