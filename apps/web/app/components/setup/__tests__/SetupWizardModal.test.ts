import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { CustomerListSchema, SETUP_STEP_KEYS, SetupProgressSchema, type SetupOutcome, type SetupProgressChange, type SetupStepKey } from '@liwan/contracts'
import { DEFAULT_STUBS, loadShared, pageStateStub, renderShared, type SharedRenderOptions } from '@liwan/ui/test/helpers/renderShared'
import * as actionSteps from '@liwan/ui/app/composables/useActionSteps'
import * as formActions from '@liwan/ui/app/utils/formActions'
import * as setupSteps from '../../../composables/setup/setupSteps'
import * as subscriptionUtils from '../../../utils/subscription'
import * as partyKindUtils from '../../../composables/customers/customerPartyKind'
import * as customerKeysUtils from '../../../composables/customers/customerKeys'

const modalFile = resolve(import.meta.dirname, '../SetupWizardModal.vue')
const companyFile = resolve(import.meta.dirname, '../SetupCompanyStep.vue')
const appsFile = resolve(import.meta.dirname, '../SetupAppsStep.vue')
const capacityFile = resolve(import.meta.dirname, '../SetupCapacityStep.vue')
const contactsFile = resolve(import.meta.dirname, '../SetupContactsStep.vue')

interface HostNode {
  tag?: string
  props: Record<string, unknown>
  children: HostNode[]
  parent: HostNode | null
}

function mountInteractive(comp: Vue.Component, props: Record<string, unknown>, stubs: Record<string, Vue.Component>) {
  const nodes: HostNode[] = []
  const makeNode = (tag?: string): HostNode => ({ tag, props: {}, children: [], parent: null })
  const renderer = Vue.createRenderer<HostNode, HostNode>({
    patchProp(el, key, _prev, next) { el.props[key] = next },
    insert(child, parent, anchor) {
      if (child.parent) {
        const prev = child.parent.children.indexOf(child)
        if (prev >= 0) child.parent.children.splice(prev, 1)
      }
      child.parent = parent
      const idx = anchor ? parent.children.indexOf(anchor) : -1
      if (idx >= 0) parent.children.splice(idx, 0, child)
      else parent.children.push(child)
    },
    remove(child) {
      if (!child.parent) return
      const idx = child.parent.children.indexOf(child)
      if (idx >= 0) child.parent.children.splice(idx, 1)
      child.parent = null
    },
    createElement(tag) {
      const node = makeNode(tag)
      nodes.push(node)
      return node
    },
    createText: () => makeNode(),
    createComment: () => makeNode(),
    setText() {},
    setElementText() {},
    parentNode: node => node.parent,
    nextSibling: node => {
      if (!node.parent) return null
      const idx = node.parent.children.indexOf(node)
      return idx >= 0 ? (node.parent.children[idx + 1] ?? null) : null
    },
  })
  const app = renderer.createApp({ render: () => Vue.h(comp, props) })
  for (const [tag, stub] of Object.entries(stubs)) app.component(tag, stub)
  app.mount(makeNode('root'))
  const byTestId = (id: string) => nodes.find(node => {
    let root = node
    while (root.parent) root = root.parent
    return root.tag === 'root' && node.props['data-testid'] === id
  })
  return { nodes, byTestId, unmount: () => app.unmount() }
}

const UModal = Vue.defineComponent({
  inheritAttrs: false,
  props: {
    open: { type: Boolean, default: false },
    title: { type: String, default: '' },
    description: { type: String, default: '' },
    dismissible: { type: Boolean, default: true },
    content: { type: Object, default: () => ({}) },
    ui: { type: Object, default: () => ({}) },
  },
  emits: ['update:open'],
  setup: (props, { slots, emit }) => () => (props.open
    ? Vue.h('div', {
        role: 'dialog',
        'aria-label': props.title,
        ...(props.content as Record<string, unknown>),
        'data-dismissible': String(props.dismissible),
        'data-ui-header': (props.ui as Record<string, string>)?.header,
        onDismiss: () => emit('update:open', false),
      }, [
        slots.header?.({ close: () => emit('update:open', false) }),
        slots.body?.(),
        slots.footer?.(),
      ])
    : null),
})
const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: [String, Object], default: '' }, label: { type: String, default: '' }, disabled: { type: Boolean, default: false }, type: { type: String, default: 'button' } },
  setup: (props, { attrs, slots }) => () => {
    const href = typeof props.to === 'string'
      ? props.to
      : props.to && typeof props.to === 'object'
        ? `${(props.to as { path?: string }).path ?? ''}${(props.to as { query?: Record<string, string> }).query ? `?${new URLSearchParams((props.to as { query?: Record<string, string> }).query).toString()}` : ''}`
        : ''
    return Vue.h(
      href ? 'a' : 'button',
      { ...attrs, type: href ? undefined : props.type, href: href || undefined, disabled: href ? undefined : props.disabled || undefined },
      slots.default ? slots.default() : props.label,
    )
  },
})
const UInput = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: String, default: '' }, disabled: { type: Boolean, default: false } },
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('input', { ...attrs, value: props.modelValue, disabled: props.disabled, onInput: (e: { target: { value: string } }) => emit('update:modelValue', e.target.value) }),
})
const UFormField = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const UAvatar = Vue.defineComponent({ setup: () => () => Vue.h('span') })
const UStepper = Vue.defineComponent({ inheritAttrs: false, setup: () => () => Vue.h('div') })
const SharedFileField = Vue.defineComponent({ setup: () => () => Vue.h('input', { type: 'file' }) })
const SharedProgress = Vue.defineComponent({ props: { value: { type: Number, default: 0 } }, setup: props => () => Vue.h('i', { 'data-progress': props.value }) })
const SharedStatusBadge = Vue.defineComponent({ props: { label: { type: String, default: '' }, tone: { type: String, default: '' } }, setup: props => () => Vue.h('span', { 'data-badge': props.tone }, props.label) })
const SharedSubCard = Vue.defineComponent({ setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
const SharedSegmentedControl = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: String, default: '' }, items: { type: Array, default: () => [] } },
  setup: (props, { attrs }) => () => Vue.h('div', { ...attrs, 'data-segmented': props.modelValue, 'data-items': (props.items as Array<{ value: string }>).map(i => i.value).join(',') }),
})
const SharedErrorState = Vue.defineComponent({ props: { title: { type: String, default: '' } }, setup: props => () => Vue.h('div', { 'data-testid': 'shared-error-state' }, props.title) })
const Marker = (id: string) => Vue.defineComponent({ emits: ['done', 'skip', 'finish', 'review', 'close', 'navigate'], setup: () => () => Vue.h('div', { 'data-testid': id }) })

const makeProgress = (outcomes: Array<SetupOutcome | null>, closed_at: string | null = null) => SetupProgressSchema.parse({
  steps: SETUP_STEP_KEYS.map((key, index) => ({ key, outcome: outcomes[index] ?? null, recorded_by: null, recorded_at: null })),
  closed_at,
  complete: outcomes.length === SETUP_STEP_KEYS.length && outcomes.every(v => v !== null),
})

const modalMessages: Record<string, string> = {
  'app.close': 'إغلاق',
  'app.stepsNav': 'خطوات المعالج',
  'setup.title': 'إعداد ليوان',
  'setup.description': 'سبع خطوات قصيرة',
  'setup.progress': '{done} من {total} خطوات',
  'setup.progressLabel': 'تقدّم الإعداد',
  'setup.welcome.title': 'مرحبًا بك في ليوان',
  'setup.complete.title': 'اكتملت جميع خطوات الإعداد',
  'setup.actions.previous': 'السابق',
  'setup.failed': 'تعذّر حفظ التغيير.',
  'setup.steps.company.title': 'بيانات الشركة',
  'setup.steps.apps.title': 'التطبيقات',
  'setup.steps.capacity.title': 'السعة والموارد',
  'setup.steps.access.title': 'الصلاحيات',
  'setup.steps.team.title': 'الفريق',
  'setup.steps.channels.title': 'قنوات التواصل',
  'setup.steps.contacts.title': 'جهات الاتصال',
}

function loadRealActionModal(messages: Record<string, string> = modalMessages) {
  return loadShared('ActionModal', {
    messages,
    modules: {
      '../data/Progress.vue': { __esModule: true, default: SharedProgress },
      '../../../composables/useActionSteps': actionSteps,
      '../../../utils/formActions': formActions,
    },
    globals: {
      usePageHeader: () => undefined,
    },
  })
}

async function renderModal(opts: {
  allowed?: boolean
  open?: boolean
  view?: 'welcome' | 'step' | 'complete'
  activeStep?: SetupStepKey
  progress?: ReturnType<typeof makeProgress> | null
  isPending?: boolean
  onStepLoad?: (step: SetupStepKey) => void
  platform?: { is_demo?: unknown }
  savedPins?: string[] | null
  interactive?: boolean
} = {}) {
  const wizard = {
    open: Vue.ref(opts.open ?? true),
    view: Vue.ref(opts.view ?? 'step'),
    activeStep: Vue.ref<SetupStepKey>(opts.activeStep ?? 'company'),
    closeWizard: vi.fn(),
    startWizard: vi.fn(),
    goToStep: vi.fn(),
    goNext: vi.fn(),
    goPrev: vi.fn(),
    maybeAutoOpen: vi.fn(),
    openWizard: vi.fn(),
  }
  const SharedActionModal = loadRealActionModal()
  const replace = vi.fn()
  const mutate = vi.fn()
  const useSetupProgress = vi.fn((_enabled: () => boolean) => ({ data: Vue.ref(opts.progress === undefined ? makeProgress(['done', null, null, null, null, null, null]) : (opts.progress ?? undefined)) }))
  const renderOptions: SharedRenderOptions = {
    messages: modalMessages,
    stubs: { ...DEFAULT_STUBS, UModal, UButton, UStepper, SharedProgress, SharedActionModal },
    globals: {
      useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1, name: 'شركة المدار' }, capabilities: ['settings.company.manage'], is_root_company: true, commercial: { mode: 'saas' }, platform: opts.platform }) }),
      useShellModel: () => ({ rail: Vue.ref({ applications: [] }), railPins: { pins: Vue.ref([]), hasSaved: Vue.ref(opts.savedPins !== null), replace } }),
      useBranding: () => ({ branding: Vue.ref({ name: 'شركة المدار' }) }),
      useRoute: () => ({ path: '/', fullPath: '/' }),
      useHydrated: () => Vue.ref(true),
    },
    modules: {
      '@liwan/ui/app/components/shared/feedback/ErrorState.vue': { __esModule: true, default: SharedErrorState },
      '@liwan/contracts': { SETUP_STEP_KEYS },
      '@/composables/setup/setupSteps': { ...setupSteps, canUseSetup: () => opts.allowed ?? true },
      '@/composables/setup/useSetupProgress': {
        useSetupProgress,
        useChangeSetupProgress: () => ({ mutate, reset: vi.fn(), isPending: Vue.ref(opts.isPending ?? false), isError: Vue.ref(false) }),
      },
      '@/composables/setup/useSetupWizard': { useSetupWizard: () => wizard, isSetupSaas: () => true },
      '@/components/setup/SetupWelcomeView.vue': { __esModule: true, default: Marker('welcome-stub') },
      '@/components/setup/SetupDemoAppsView.vue': { __esModule: true, default: Vue.defineComponent({
        emits: ['save', 'skip', 'close'],
        setup: (_, { emit }) => () => Vue.h('div', { 'data-testid': 'demo-apps-stub' }, [
          Vue.h('button', { 'data-testid': 'demo-save-stub', onClick: () => emit('save', ['hr']) }),
          Vue.h('button', { 'data-testid': 'demo-skip-stub', onClick: () => emit('skip') }),
          Vue.h('button', { 'data-testid': 'demo-close-stub', onClick: () => emit('close') }),
        ]),
      }) },
      '@/components/setup/SetupCompleteView.vue': { __esModule: true, default: Marker('complete-stub') },
      get ['@/components/setup/SetupCompanyStep.vue']() { opts.onStepLoad?.('company'); return { __esModule: true, default: Marker('step-company-stub') } },
      get ['@/components/setup/SetupAppsStep.vue']() { opts.onStepLoad?.('apps'); return { __esModule: true, default: Marker('step-apps-stub') } },
      get ['@/components/setup/SetupCapacityStep.vue']() { opts.onStepLoad?.('capacity'); return { __esModule: true, default: Marker('step-capacity-stub') } },
      get ['@/components/setup/SetupAccessStep.vue']() { opts.onStepLoad?.('access'); return { __esModule: true, default: Marker('step-access-stub') } },
      get ['@/components/setup/SetupTeamStep.vue']() { opts.onStepLoad?.('team'); return { __esModule: true, default: Marker('step-team-stub') } },
      get ['@/components/setup/SetupChannelsStep.vue']() { opts.onStepLoad?.('channels'); return { __esModule: true, default: Marker('step-channels-stub') } },
      get ['@/components/setup/SetupContactsStep.vue']() { opts.onStepLoad?.('contacts'); return { __esModule: true, default: Marker('step-contacts-stub') } },
    },
  }
  const mounted = opts.interactive ? mountInteractive(loadShared(modalFile, renderOptions), {}, renderOptions.stubs!) : null
  const html = opts.interactive ? '' : await renderShared(modalFile, {}, {}, renderOptions)
  return { html, mounted, wizard, useSetupProgress, replace, mutate }
}

describe('SetupWizardModal', () => {
  it('opens the first demo choice for unset pins but respects saved empty and saved subsets', async () => {
    const fresh = await renderModal({ platform: { is_demo: true }, savedPins: null, progress: null })
    expect(fresh.wizard.openWizard).toHaveBeenCalledWith({ view: 'welcome' })
    for (const savedPins of [[], ['hr']]) {
      const saved = await renderModal({ platform: { is_demo: true }, savedPins, progress: null })
      expect(saved.wizard.openWizard).not.toHaveBeenCalled()
    }
  })

  it('saves or skips demo pins and closes without changing tenant setup progress', async () => {
    for (const [action, ids] of [['demo-save-stub', ['hr']], ['demo-skip-stub', []]] as const) {
      const run = await renderModal({ platform: { is_demo: true }, savedPins: null, progress: null, interactive: true })
      try {
        ;(run.mounted!.byTestId(action)!.props.onClick as () => void)()
        expect(run.replace).toHaveBeenCalledWith(ids)
        expect(run.wizard.closeWizard).toHaveBeenCalledOnce()
        expect(run.mutate).not.toHaveBeenCalled()
        expect(run.wizard.startWizard).not.toHaveBeenCalled()
      } finally { run.mounted!.unmount() }
    }
  })

  it('persists first dismissal but preserves saved application choices when closing the reopened summary', async () => {
    for (const savedPins of [null, [], ['hr']]) {
      const run = await renderModal({ platform: { is_demo: true }, savedPins, progress: null, interactive: true })
      try {
        ;(run.mounted!.byTestId('demo-close-stub')!.props.onClick as () => void)()
        if (savedPins === null) expect(run.replace).toHaveBeenCalledWith([])
        else expect(run.replace).not.toHaveBeenCalled()
        expect(run.wizard.closeWizard).toHaveBeenCalledOnce()
        expect(run.mutate).not.toHaveBeenCalled()
      } finally { run.mounted!.unmount() }
    }
  })

  it('skips a reopened summary without resetting saved applications', async () => {
    const run = await renderModal({ platform: { is_demo: true }, savedPins: ['hr'], progress: null, interactive: true })
    try {
      ;(run.mounted!.byTestId('demo-skip-stub')!.props.onClick as () => void)()
      expect(run.replace).not.toHaveBeenCalled()
      expect(run.wizard.closeWizard).toHaveBeenCalledOnce()
    } finally { run.mounted!.unmount() }
  })

  it('replaces every demo wizard view with application selection even without setup permission', async () => {
    for (const view of ['welcome', 'step', 'complete'] as const) {
      const onStepLoad = vi.fn()
      const { html, useSetupProgress, replace } = await renderModal({ view, platform: { is_demo: true }, allowed: false, progress: null, onStepLoad })
      expect(html).toContain('demo-apps-stub')
      expect(html).not.toContain('welcome-stub')
      expect(html).not.toContain('setup-wizard-rail')
      expect(html).not.toContain('setup-modal-prev')
      expect(onStepLoad).not.toHaveBeenCalled()
      expect(useSetupProgress.mock.calls[0]![0]()).toBe(false)
      expect(replace).not.toHaveBeenCalled()
    }
  })

  it('does not treat a string or a missing flag as a demo', async () => {
    for (const platform of [undefined, { is_demo: false }, { is_demo: 'true' }]) {
      const { html } = await renderModal({ view: 'welcome', platform })
      expect(html).toContain('welcome-stub')
      expect(html).not.toContain('demo-apps-stub')
    }
  })

  it('does not load step bodies while closed, unauthorized, or setup is finished', async () => {
    const onStepLoad = vi.fn()
    for (const opts of [
      { open: false },
      { allowed: false },
      { progress: makeProgress(['done'], '2026-12-18T10:00:00Z') },
    ]) {
      await renderModal({ ...opts, onStepLoad })
    }
    expect(onStepLoad).not.toHaveBeenCalled()
  })

  it('loads only the active step body and preserves the full navigation rail', async () => {
    const onStepLoad = vi.fn()
    const { html } = await renderModal({ activeStep: 'capacity', onStepLoad })
    expect(onStepLoad.mock.calls.map(([step]) => step)).toEqual(['capacity'])
    expect(html).toContain('step-capacity-stub')
    for (const key of SETUP_STEP_KEYS) expect(html).toContain(`setup-rail-${key}`)
    expect(html).not.toContain('step-company-stub')
  })

  it('warms only the first unfinished body during welcome without rendering it', async () => {
    const onStepLoad = vi.fn()
    const { html } = await renderModal({ view: 'welcome', onStepLoad })
    expect(onStepLoad.mock.calls.map(([step]) => step)).toEqual(['apps'])
    expect(html).toContain('welcome-stub')
    expect(html).not.toContain('step-apps-stub')
  })

  it('does not preload steps from the complete view or when all steps are handled', async () => {
    const onStepLoad = vi.fn()
    const progress = makeProgress(SETUP_STEP_KEYS.map(() => 'done'))
    await renderModal({ view: 'complete', progress, onStepLoad })
    await renderModal({ view: 'welcome', progress, onStepLoad })
    expect(onStepLoad).not.toHaveBeenCalled()
  })

  it('renders nothing when the user cannot use setup or the wizard is closed', async () => {
    expect((await renderModal({ allowed: false })).html).not.toContain('setup-wizard-modal')
    expect((await renderModal({ progress: makeProgress(['done'], '2026-12-18T10:00:00Z') })).html).not.toContain('setup-wizard-modal')
  })

  it('renders the welcome and complete views with sr-only header and without duplicate header controls or the step rail', async () => {
    const welcome = (await renderModal({ view: 'welcome' })).html
    expect(welcome).toContain('data-testid="setup-wizard-modal"')
    expect(welcome).toContain('data-ui-header="sr-only p-0 border-0 min-h-0"')
    expect(welcome).toContain('data-testid="welcome-stub"')
    expect(welcome).not.toContain('setup-wizard-rail')
    expect(welcome).not.toContain('setup-modal-prev')
    expect(welcome).not.toContain('setup-modal-close')

    const complete = (await renderModal({ view: 'complete', progress: makeProgress(SETUP_STEP_KEYS.map(() => 'done')) })).html
    expect(complete).toContain('data-testid="setup-wizard-modal"')
    expect(complete).toContain('data-ui-header="sr-only p-0 border-0 min-h-0"')
    expect(complete).toContain('data-testid="complete-stub"')
    expect(complete).not.toContain('setup-wizard-rail')
    expect(complete).not.toContain('setup-modal-prev')
    expect(complete).not.toContain('setup-modal-close')
  })

  it('renders all 7 steps in order (with capacity right after apps), shows progress & statuses, and disables controls while pending', async () => {
    const progress = makeProgress(['done', 'skipped', null, null, null, null, null])
    const { html } = await renderModal({ view: 'step', activeStep: 'capacity', progress, isPending: true })
    expect(html).toContain('data-testid="setup-wizard-rail"')
    expect(html).toMatch(/data-testid="setup-modal-progress"[^>]*>2 من 7 خطوات<\/span>/)
    expect(html).toContain('data-testid="setup-modal-prev"')
    expect(html).toContain('data-testid="setup-modal-close"')
    const positions = SETUP_STEP_KEYS.map(key => html.indexOf(`data-testid="setup-rail-${key}"`))
    expect(positions.every(pos => pos >= 0)).toBe(true)
    expect(positions).toEqual([...positions].sort((a, b) => a - b))
    expect(html).toContain('data-testid="step-capacity-stub"')
    expect(html).toMatch(/data-testid="setup-rail-company"[^>]*data-step-status="complete"/)
    expect(html).toMatch(/data-testid="setup-rail-apps"[^>]*data-step-status="skipped"/)
    expect(html).toMatch(/<button[^>]*disabled[^>]*data-testid="setup-rail-company"|<button[^>]*data-testid="setup-rail-company"[^>]*disabled/)
    expect(html).toMatch(/<button[^>]*disabled[^>]*data-testid="setup-modal-prev"|<button[^>]*data-testid="setup-modal-prev"[^>]*disabled/)
    expect(html).toMatch(/<button[^>]*disabled[^>]*data-testid="setup-modal-close"|<button[^>]*data-testid="setup-modal-close"[^>]*disabled/)
  })

  it('renders shared failure feedback when an active step import rejects during SSR', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      const { html } = await renderModal({ onStepLoad: () => { throw new Error('chunk unavailable') } })
      expect(html).toContain('shared-error-state')
      expect(html).toContain('setup-wizard-rail')
    } finally {
      log.mockRestore()
    }
  })

  it.each([false, true])('shows and retries a rejected step load without recording progress (navigate before rejection: %s)', async (navigateBeforeRejection) => {
    const mutate = vi.fn()
    const activeStep = Vue.ref<SetupStepKey>('company')
    let rejectLoad!: (error: Error) => void
    const pendingLoad = Object.assign(new Promise<never>((_resolve, reject) => { rejectLoad = reject }), { __esModule: true })
    const companyLoad = vi.fn()
      .mockReturnValueOnce(pendingLoad)
      .mockReturnValue({ __esModule: true, default: Marker('step-company-stub') })
    const ErrorState = Vue.defineComponent({
      emits: ['retry'],
      setup: (_, { attrs, emit }) => () => Vue.h('button', {
        ...attrs, role: 'alert', onClick: () => emit('retry'),
      }, 'إعادة المحاولة'),
    })
    const SharedActionModal = loadRealActionModal()
    const stubs = { ...DEFAULT_STUBS, UModal, UButton, UStepper, SharedProgress, SharedActionModal, SharedErrorState: ErrorState }
    const comp = loadShared(modalFile, {
      messages: modalMessages,
      stubs,
      globals: {
        useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1 }, commercial: { mode: 'saas' } }) }),
        useShellModel: () => ({ rail: Vue.ref({ applications: [] }), railPins: { pins: Vue.ref([]), hasSaved: Vue.ref(true), replace: vi.fn() } }),
      useBranding: () => ({ branding: Vue.ref(null) }),
        useRoute: () => ({ path: '/', fullPath: '/' }),
        useHydrated: () => Vue.ref(true),
      },
      modules: {
        '@liwan/ui/app/components/shared/feedback/ErrorState.vue': { __esModule: true, default: ErrorState },
        '@liwan/contracts': { SETUP_STEP_KEYS },
        '@/composables/setup/setupSteps': { ...setupSteps, canUseSetup: () => true },
        '@/composables/setup/useSetupProgress': {
          useSetupProgress: () => ({ data: Vue.ref(makeProgress([])) }),
          useChangeSetupProgress: () => ({ mutate, reset: vi.fn(), isPending: Vue.ref(false), isError: Vue.ref(false) }),
        },
        '@/composables/setup/useSetupWizard': {
          useSetupWizard: () => ({
            open: Vue.ref(true), view: Vue.ref('step'), activeStep,
            closeWizard: vi.fn(), startWizard: vi.fn(),
            goToStep: (step: SetupStepKey) => { activeStep.value = step },
            goNext: vi.fn(), goPrev: vi.fn(), maybeAutoOpen: vi.fn(),
          }),
          isSetupSaas: () => true,
        },
        '@/components/setup/SetupWelcomeView.vue': { __esModule: true, default: Marker('welcome-stub') },
        '@/components/setup/SetupDemoAppsView.vue': { __esModule: true, default: Marker('demo-apps-stub') },
      '@/components/setup/SetupCompleteView.vue': { __esModule: true, default: Marker('complete-stub') },
        get ['@/components/setup/SetupCompanyStep.vue']() { return companyLoad() },
        '@/components/setup/SetupAppsStep.vue': { __esModule: true, default: Marker('step-apps-stub') },
      },
    })
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    const mounted = mountInteractive(comp, {}, stubs)
    const settle = async () => { for (let tick = 0; tick < 20; tick++) await Vue.nextTick() }
    try {
      await settle()
      expect(companyLoad).toHaveBeenCalledTimes(1)
      if (navigateBeforeRejection) {
        ;(mounted.byTestId('setup-rail-apps')!.props.onClick as () => void)()
        await settle()
      }
      rejectLoad(new Error('chunk unavailable'))
      await settle()
      if (navigateBeforeRejection) {
        expect(activeStep.value).toBe('apps')
        expect(mounted.byTestId('step-apps-stub')).toBeDefined()
        expect(mounted.byTestId('setup-step-load-error')).toBeUndefined()
        ;(mounted.byTestId('setup-rail-company')!.props.onClick as () => void)()
        await settle()
      }
      expect(mounted.byTestId('setup-step-load-error')?.props.role).toBe('alert')
      for (const step of SETUP_STEP_KEYS) expect(mounted.byTestId(`setup-rail-${step}`)).toBeDefined()
      ;(mounted.byTestId('setup-step-load-error')!.props.onClick as () => void)()
      await settle()
      expect(companyLoad).toHaveBeenCalledTimes(2)
      expect(mounted.byTestId('setup-step-load-error')).toBeUndefined()
      expect(mounted.byTestId('step-company-stub')).toBeDefined()
      expect(activeStep.value).toBe('company')
      expect(mutate).not.toHaveBeenCalled()
    } finally {
      mounted.unmount()
      log.mockRestore()
    }
  })

  it('calls markAndAdvance, finishSetup, and change.reset() when switching steps or closing', async () => {
    const mutate = vi.fn((body: SetupProgressChange, opts?: { onSuccess?: (p: ReturnType<typeof makeProgress>) => void }) => {
      if ('step' in body) {
        opts?.onSuccess?.(makeProgress(['done', 'done', 'done', 'done', 'done', 'done', 'done']))
      } else {
        opts?.onSuccess?.(makeProgress(['done', 'done', 'done', 'done', 'done', 'done', 'done'], '2026-12-18T10:00:00Z'))
      }
    })
    const reset = vi.fn()
    const isPending = Vue.ref(false)
    const open = Vue.ref(true)
    const view = Vue.ref<'welcome' | 'step' | 'complete'>('step')
    const activeStep = Vue.ref<SetupStepKey>('company')
    const goToStep = vi.fn((step: SetupStepKey) => {
      view.value = 'step'
      activeStep.value = step
    })
    const goNext = vi.fn()
    const goPrev = vi.fn()
    const closeWizard = vi.fn(() => { open.value = false })

    let emitCompanyDone: (() => void) | undefined
    let emitCompleteFinish: (() => void) | undefined
    let emitCompleteReview: ((step: SetupStepKey) => void) | undefined
    const CompanyStub = Vue.defineComponent({
      emits: ['done', 'skip', 'navigate'],
      setup(_, { emit }) {
        emitCompanyDone = () => emit('done')
        return () => Vue.h('div', { 'data-testid': 'step-company-stub' })
      },
    })
    const CompleteStub = Vue.defineComponent({
      emits: ['finish', 'review', 'close'],
      setup(_, { emit }) {
        emitCompleteFinish = () => emit('finish')
        emitCompleteReview = (step: SetupStepKey) => emit('review', step)
        return () => Vue.h('div', { 'data-testid': 'complete-stub' })
      },
    })

    const SharedActionModal = loadRealActionModal()
    const modalStubs = { ...DEFAULT_STUBS, UModal, UButton, UStepper, SharedProgress, SharedActionModal }
    const comp = loadShared(modalFile, {
      messages: modalMessages,
      stubs: modalStubs,
      globals: {
        useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1, name: 'شركة المدار' }, capabilities: ['settings.company.manage'], is_root_company: true, commercial: { mode: 'saas' } }) }),
        useShellModel: () => ({ rail: Vue.ref({ applications: [] }), railPins: { pins: Vue.ref([]), hasSaved: Vue.ref(true), replace: vi.fn() } }),
      useBranding: () => ({ branding: Vue.ref({ name: 'شركة المدار' }) }),
        useRoute: () => ({ path: '/', fullPath: '/' }),
        useHydrated: () => Vue.ref(true),
      },
      modules: {
        '@liwan/ui/app/components/shared/feedback/ErrorState.vue': { __esModule: true, default: SharedErrorState },
        '@liwan/contracts': { SETUP_STEP_KEYS },
        '@/composables/setup/setupSteps': { ...setupSteps, canUseSetup: () => true },
        '@/composables/setup/useSetupProgress': {
          useSetupProgress: () => ({ data: Vue.ref(makeProgress(['done', 'done', 'done', 'done', 'done', 'done', null])) }),
          useChangeSetupProgress: () => ({ mutate, reset, isPending, isError: Vue.ref(true) }),
        },
        '@/composables/setup/useSetupWizard': {
          useSetupWizard: () => ({ open, view, activeStep, closeWizard, startWizard: vi.fn(), goToStep, goNext, goPrev, maybeAutoOpen: vi.fn() }),
          isSetupSaas: () => true,
        },
        '@/components/setup/SetupWelcomeView.vue': { __esModule: true, default: Marker('welcome-stub') },
        '@/components/setup/SetupDemoAppsView.vue': { __esModule: true, default: Marker('demo-apps-stub') },
      '@/components/setup/SetupCompleteView.vue': { __esModule: true, default: CompleteStub },
        '@/components/setup/SetupCompanyStep.vue': { __esModule: true, default: CompanyStub },
        '@/components/setup/SetupAppsStep.vue': { __esModule: true, default: Marker('step-apps-stub') },
        '@/components/setup/SetupCapacityStep.vue': { __esModule: true, default: Marker('step-capacity-stub') },
        '@/components/setup/SetupAccessStep.vue': { __esModule: true, default: Marker('step-access-stub') },
        '@/components/setup/SetupTeamStep.vue': { __esModule: true, default: Marker('step-team-stub') },
        '@/components/setup/SetupChannelsStep.vue': { __esModule: true, default: Marker('step-channels-stub') },
        '@/components/setup/SetupContactsStep.vue': { __esModule: true, default: Marker('step-contacts-stub') },
      },
    })

    const mounted = mountInteractive(comp, {}, modalStubs)
    await Vue.nextTick()
    try {
      // Clicking another rail button clears stale errors via change.reset() and switches step.
      const appsRail = mounted.byTestId('setup-rail-apps')!
      ;(appsRail.props.onClick as () => void)()
      await Vue.nextTick()
      expect(reset).toHaveBeenCalledTimes(1)
      expect(goToStep).toHaveBeenCalledWith('apps')

      // Previous header action clears stale errors and calls goPrev().
      const prevBtn = mounted.byTestId('setup-modal-prev')!
      ;(prevBtn.props.onClick as () => void)()
      expect(goPrev).toHaveBeenCalledTimes(1)

      // While pending, rail click is ignored.
      isPending.value = true
      await Vue.nextTick()
      const companyRail = mounted.byTestId('setup-rail-company')!
      ;(companyRail.props.onClick as () => void)()
      await Vue.nextTick()
      expect(goToStep).toHaveBeenCalledTimes(1)

      // Mark step done -> server returns complete=true -> transitions to complete view.
      isPending.value = false
      activeStep.value = 'company'
      await Vue.nextTick()
      emitCompanyDone!()
      await Vue.nextTick()
      expect(mutate).toHaveBeenCalledWith({ step: 'company', outcome: 'done' }, expect.any(Object))
      expect(view.value).toBe('complete')

      // Reviewing a non-first step from the complete view preserves that target step.
      emitCompleteReview!('apps')
      await Vue.nextTick()
      await Vue.nextTick()
      expect(view.value).toBe('step')
      expect(activeStep.value).toBe('apps')

      // Return to complete view, then clicking finish sends { closed: true } and closes modal.
      view.value = 'complete'
      await Vue.nextTick()
      emitCompleteFinish!()
      await Vue.nextTick()
      expect(mutate).toHaveBeenCalledWith({ closed: true }, expect.any(Object))
      expect(closeWizard).toHaveBeenCalled()
    } finally {
      mounted.unmount()
    }
  })

  it('closes via SharedActionModal close button and clears pending error state', async () => {
    const reset = vi.fn()
    const open = Vue.ref(true)
    const closeWizard = vi.fn(() => { open.value = false })
    const SharedActionModal = loadRealActionModal()
    const modalStubs = { ...DEFAULT_STUBS, UModal, UButton, UStepper, SharedProgress, SharedActionModal }
    const comp = loadShared(modalFile, {
      messages: modalMessages,
      stubs: modalStubs,
      globals: {
        useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1, name: 'شركة المدار' }, capabilities: ['settings.company.manage'], is_root_company: true, commercial: { mode: 'saas' } }) }),
        useShellModel: () => ({ rail: Vue.ref({ applications: [] }), railPins: { pins: Vue.ref([]), hasSaved: Vue.ref(true), replace: vi.fn() } }),
      useBranding: () => ({ branding: Vue.ref({ name: 'شركة المدار' }) }),
        useRoute: () => ({ path: '/', fullPath: '/' }),
        useHydrated: () => Vue.ref(true),
      },
      modules: {
        '@liwan/ui/app/components/shared/feedback/ErrorState.vue': { __esModule: true, default: SharedErrorState },
        '@liwan/contracts': { SETUP_STEP_KEYS },
        '@/composables/setup/setupSteps': { ...setupSteps, canUseSetup: () => true },
        '@/composables/setup/useSetupProgress': {
          useSetupProgress: () => ({ data: Vue.ref(makeProgress(['done'])) }),
          useChangeSetupProgress: () => ({ mutate: vi.fn(), reset, isPending: Vue.ref(false), isError: Vue.ref(false) }),
        },
        '@/composables/setup/useSetupWizard': {
          useSetupWizard: () => ({ open, view: Vue.ref('step'), activeStep: Vue.ref<SetupStepKey>('company'), closeWizard, startWizard: vi.fn(), goToStep: vi.fn(), goNext: vi.fn(), goPrev: vi.fn(), maybeAutoOpen: vi.fn() }),
          isSetupSaas: () => true,
        },
        '@/components/setup/SetupWelcomeView.vue': { __esModule: true, default: Marker('welcome-stub') },
        '@/components/setup/SetupDemoAppsView.vue': { __esModule: true, default: Marker('demo-apps-stub') },
      '@/components/setup/SetupCompleteView.vue': { __esModule: true, default: Marker('complete-stub') },
        '@/components/setup/SetupCompanyStep.vue': { __esModule: true, default: Marker('step-company-stub') },
      },
    })
    const mounted = mountInteractive(comp, {}, modalStubs)
    await Vue.nextTick()
    try {
      const closeBtn = mounted.byTestId('setup-modal-close')!
      ;(closeBtn.props.onClick as () => void)()
      await Vue.nextTick()
      expect(closeWizard).toHaveBeenCalledTimes(1)
      expect(reset).toHaveBeenCalled()
    } finally {
      mounted.unmount()
    }
  })
})

describe('SetupCompanyStep error and permission resilience', () => {
  const companyMessages = {
    'setup.steps.company.title': 'بيانات الشركة',
    'setup.steps.company.purpose': 'اسم الشركة وشعارها',
    'setup.notes.permission': 'لا صلاحية',
    'setup.company.openFullSettings': 'إعدادات الشركة الكاملة',
    'setup.actions.skip': 'تخطَّ',
    'setup.actions.saveAndContinue': 'حفظ والمتابعة',
  }

  it('keeps Skip button available when lacking read permission or when profile load fails', async () => {
    for (const opts of [{ canRead: false, error: null }, { canRead: true, error: new Error('503') }]) {
      const html = await renderShared(companyFile, {}, {}, {
        messages: companyMessages,
        stubs: { ...DEFAULT_STUBS, UButton, UInput, UFormField, UAvatar, SharedFileField, SharedPageState: pageStateStub },
        globals: {
          useAccess: () => ({ can: (c: string) => (opts.canRead && c === 'settings.company.read') }),
          useHydrated: () => Vue.ref(true),
          useId: () => 'company-form-id',
        },
        modules: {
          '@liwan/ui/app/utils/avatarTone': { avatarProps: () => ({}) },
          '@/composables/useApi': { ApiError: Error },
          '@/utils/formFeedback': { saveErrorMessage: () => 'err' },
          '@/composables/useCompanyProfile': {
            useCompanyProfile: () => ({ data: Vue.ref(undefined), isLoading: Vue.ref(false), error: Vue.ref(opts.error), refetch: vi.fn() }),
            useUpdateCompany: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
            useUploadCompanyLogo: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
          },
        },
      })
      expect(html).toContain('data-testid="setup-company-skip"')
      expect(html).not.toContain('data-testid="setup-company-save"')
    }
  })
})

describe('SetupAppsStep & SetupCapacityStep commercial modes, applied subscription & live pricing', () => {
  const sar = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
  const livePlan = {
    id: 'plan-1',
    name: 'Growth',
    trial_days: 14,
    included_users: 5,
    included_storage_mb: 20 * 1024,
    storage_step_mb: 10 * 1024,
    storage_step_threshold_mb: 100 * 1024,
    storage_large_step_mb: 100 * 1024,
    included_extra_branches: 0,
    prices: [
      { cadence: { unit: 'month' as const, count: 1 }, amount: sar(0) },
      { cadence: { unit: 'year' as const, count: 1 }, amount: sar(0) },
    ],
    user_prices: [
      { cadence: { unit: 'month' as const, count: 1 }, amount: sar(2900) },
      { cadence: { unit: 'year' as const, count: 1 }, amount: sar(29000) },
    ],
    storage_prices: [
      { cadence: { unit: 'month' as const, count: 1 }, amount: sar(500) },
      { cadence: { unit: 'year' as const, count: 1 }, amount: sar(5000) },
    ],
    extra_branch_prices: [
      { cadence: { unit: 'month' as const, count: 1 }, amount: sar(9900) },
      { cadence: { unit: 'year' as const, count: 1 }, amount: sar(99000) },
    ],
  }
  const liveBundle = {
    id: 'bundle-crm',
    name: 'إدارة العملاء',
    prices: [
      { cadence: { unit: 'month' as const, count: 1 }, amount: sar(14900) },
      { cadence: { unit: 'year' as const, count: 1 }, amount: sar(149000) },
    ],
  }
  const capacityMessages: Record<string, string> = {
    'setup.steps.capacity.title': 'السعة والموارد',
    'setup.steps.capacity.purpose': 'حدّد السعة',
    'setup.steps.capacity.action': 'افتح إعدادات الاشتراك',
    'setup.steps.capacity.holder': 'مسؤول الاشتراك',
    'setup.notes.permissionHolder': 'يكملها {holder}',
    'setup.capacity.nonSaasTitle': 'السعة تُدار محليًا',
    'setup.capacity.nonSaasDescription': 'دون باقات سحابية.',
    'setup.capacity.existingSubTitle': 'اشتراكك مفعّل حاليًا',
    'setup.capacity.existingSubDescription': 'يمكنك تعديل الاشتراك.',
    'setup.capacity.openBilling': 'تعديل الاشتراك',
    'setup.pricing.perMonth': '/ شهريًا',
    'setup.pricing.perYear': '/ سنويًا',
    'subscription.sectionError': 'تعذّر التحميل',
    'subscription.change.empty': 'لا توجد باقات',
    'subscription.change.users': 'المستخدمون',
    'subscription.change.included': 'مضمَّن {count}',
    'subscription.change.storage': 'التخزين',
    'subscription.change.gib': 'جيجابايت',
    'subscription.change.perStorageNone': 'ضمن المشمول',
    'subscription.change.branches': 'الفروع الإضافية',
    'subscription.change.includedBranches': 'لا فروع | فرع واحد | فرعان | {count} فروع | {count} فرعًا | {count} فرع',
    'setup.capacity.perExtraUserMonth': '/ مستخدم شهريًا',
    'setup.capacity.perExtraUserYear': '/ مستخدم سنويًا',
    'setup.capacity.usersValue': '{count} مستخدم',
    'setup.capacity.storageIncludedHint': 'مضمَّن: {gb} {unit}',
    'setup.capacity.storageValue': '{gb} {unit}',
    'setup.capacity.perExtraBranchMonth': '/ فرع شهريًا',
    'setup.capacity.perExtraBranchYear': '/ فرع سنويًا',
    'setup.capacity.branchesValue': '{count} فرع',
    'setup.capacity.summaryTitle': 'ملخص التطبيقات والسعة',
    'setup.capacity.editApps': 'تعديل التطبيقات',
    'setup.capacity.noSelectedApps': 'لا تطبيقات مختارة',
    'setup.capacity.estimatedTotal': 'الإجمالي التقديري',
    'setup.actions.skip': 'تخطَّ',
    'setup.actions.continue': 'حفظ والمتابعة',
  }

  const SarStub = Vue.defineComponent({
    props: { minor: { type: Number, required: true }, period: { type: String, default: '' } },
    setup: props => () => Vue.h('span', { 'data-sar-minor': props.minor }, `${props.minor}${props.period ? ` ${props.period}` : ''}`),
  })

  it('hides commercial add-ons in non_saas on SetupAppsStep (R8)', async () => {
    const html = await renderShared(appsFile, {}, {}, {
      messages: {
        'setup.steps.apps.title': 'التطبيقات',
        'setup.steps.apps.purpose': 'ثبّت تطبيقاتك',
        'setup.apps.includedTitle': 'تطبيقات مساحة العمل',
        'setup.apps.pinHint': 'ثبّت ما تحتاجه',
        'setup.apps.noActiveApps': 'لا تطبيقات',
        'setup.actions.skip': 'تخطَّ',
        'setup.actions.continue': 'حفظ والمتابعة',
      },
      stubs: { ...DEFAULT_STUBS, UButton, SharedStatusBadge, SharedErrorState },
      globals: { useHydrated: () => Vue.ref(true) },
      modules: {
        '@/composables/useAppCards': { useAppCards: () => ({ cards: Vue.ref([]) }) },
        '@/composables/useRailPins': { useRailPins: () => ({ pins: Vue.ref([]), toggle: vi.fn() }) },
        '@/composables/useAvailableAddons': { useAvailableAddons: () => ({ addons: Vue.ref([]), loading: Vue.ref(false), failed: Vue.ref(false), refetch: vi.fn() }) },
        '@/composables/setup/useSetupWizard': {
          useSetupCatalog: () => ({
            isSaas: Vue.ref(false),
            canRead: Vue.ref(false),
            canManage: Vue.ref(false),
            vendorSupport: Vue.ref(false),
            catalog: Vue.ref(null),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
          findCadencePrice: () => null,
        },
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
      },
    })
    expect(html).not.toContain('setup-apps-addons')
  })

  it('lists /subscription/change?add=<bundleId> links for a workspace without a subscription', async () => {
    const html = await renderShared(appsFile, {}, {}, {
      messages: {
        'setup.steps.apps.title': 'التطبيقات',
        'setup.steps.apps.purpose': 'ثبّت تطبيقاتك',
        'setup.apps.includedTitle': 'تطبيقات مساحة العمل',
        'setup.apps.pinHint': 'ثبّت ما تحتاجه',
        'setup.apps.noActiveApps': 'لا تطبيقات',
        'setup.apps.addonsTitle': 'التطبيقات الإضافية المتاحة',
        'setup.apps.addonsSubtitle': 'اختر التطبيقات',
        'setup.pricing.perMonth': '/ شهريًا',
        'setup.pricing.perYear': '/ سنويًا',
        'launcher.available.addShort': 'إضافة',
        'launcher.available.addAction': 'إضافة تطبيق',
        'setup.actions.skip': 'تخطَّ',
        'setup.actions.continue': 'حفظ والمتابعة',
      },
      stubs: { ...DEFAULT_STUBS, UButton, SharedStatusBadge, SharedErrorState },
      globals: { useHydrated: () => Vue.ref(true) },
      modules: {
        '@/composables/useAppCards': { useAppCards: () => ({ cards: Vue.ref([]) }) },
        '@/composables/useRailPins': { useRailPins: () => ({ pins: Vue.ref([]), toggle: vi.fn() }) },
        '@/composables/useAvailableAddons': {
          useAvailableAddons: () => ({
            addons: Vue.ref([{
              bundleId: 'bundle-crm',
              appId: 'crm',
              icon: 'i-lucide-briefcase',
              labelKey: null,
              descriptionKey: null,
              nameAr: 'إدارة العملاء',
              nameEn: 'CRM',
              fallbackDescription: '',
              primaryPrice: liveBundle.prices[0]!,
              secondaryPrice: liveBundle.prices[1]!,
            }]),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
        },
        '@/composables/setup/useSetupWizard': {
          useSetupCatalog: () => ({
            isSaas: Vue.ref(true),
            canRead: Vue.ref(true),
            canManage: Vue.ref(true),
            vendorSupport: Vue.ref(false),
            catalog: Vue.ref({ plans: [livePlan], bundles: [liveBundle] }),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
          findCadencePrice: (prices: Array<{ cadence: { unit: string; count: number }; amount: unknown }> | undefined, unit: string) => (
            prices?.find(p => p.cadence.unit === unit && p.cadence.count === 1) ?? null
          ),
        },
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
      },
    })
    expect(html).toContain('data-testid="setup-apps-upgrade-list"')
    expect(html).toContain('href="/subscription/change?add=bundle-crm"')
    expect(html).toContain('data-sar-minor="14900"')
    expect(html).toContain('data-sar-minor="149000"')
  })

  it('renders non-SaaS calm informational card on SetupCapacityStep with zero pricing (R8)', async () => {
    const html = await renderShared(capacityFile, {}, {}, {
      messages: capacityMessages,
      stubs: { ...DEFAULT_STUBS, UButton, SharedSubCard, SharedStatusBadge, SharedErrorState },
      globals: { useHydrated: () => Vue.ref(true) },
      modules: {
        '@/utils/subscription': subscriptionUtils,
        '@/composables/setup/useSetupWizard': {
          useSetupCatalog: () => ({
            isSaas: Vue.ref(false),
            canRead: Vue.ref(false),
            canManage: Vue.ref(false),
            vendorSupport: Vue.ref(false),
            catalog: Vue.ref(null),
            subscription: Vue.ref(null),
            plan: Vue.ref(null),
            hasAppliedSubscription: Vue.ref(false),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
          findCadencePrice: () => null,
        },
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
      },
    })
    expect(html).toContain('data-testid="setup-capacity-non-saas"')
    expect(html).toContain('data-testid="setup-capacity-skip"')
    expect(html).not.toContain('setup-capacity-summary')
  })

  it('keeps Skip available on SetupCapacityStep when catalog fails (503) or returns zero plans', async () => {
    for (const failed of [true, false]) {
      const html = await renderShared(capacityFile, {}, {}, {
        messages: capacityMessages,
        stubs: { ...DEFAULT_STUBS, UButton, SharedSubCard, SharedStatusBadge, SharedErrorState },
        globals: { useHydrated: () => Vue.ref(true) },
        modules: {
          '@/utils/subscription': subscriptionUtils,
          '@/composables/setup/useSetupWizard': {
            useSetupCatalog: () => ({
              isSaas: Vue.ref(true),
              canRead: Vue.ref(true),
              canManage: Vue.ref(true),
              vendorSupport: Vue.ref(false),
              catalog: Vue.ref(failed ? null : { plans: [], bundles: [] }),
              subscription: Vue.ref(null),
              plan: Vue.ref(null),
              hasAppliedSubscription: Vue.ref(false),
              loading: Vue.ref(false),
              failed: Vue.ref(failed),
              refetch: vi.fn(),
            }),
            findCadencePrice: () => null,
          },
          '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
        },
      })
      expect(html).toContain('data-testid="setup-capacity-skip"')
      expect(html).toContain(failed ? 'data-testid="setup-capacity-error"' : 'data-testid="setup-capacity-empty"')
    }
  })

  it('shows applied subscription values as read-only, totals them with applied add-ons, and keeps the billing link as the only subscription button', async () => {
    const html = await renderShared(capacityFile, {}, {}, {
      messages: capacityMessages,
      stubs: { ...DEFAULT_STUBS, UButton, SharedSubCard, SharedStatusBadge, SharedErrorState },
      globals: { useHydrated: () => Vue.ref(true) },
      modules: {
        '@/utils/subscription': subscriptionUtils,
        '@/composables/setup/useSetupWizard': {
          useSetupCatalog: () => ({
            isSaas: Vue.ref(true),
            canRead: Vue.ref(true),
            canManage: Vue.ref(true),
            vendorSupport: Vue.ref(false),
            catalog: Vue.ref({ plans: [livePlan], bundles: [liveBundle] }),
            subscription: Vue.ref({
              id: 'sub-1',
              revision: 2,
              state: 'active',
              applied: {
                plan_revision_id: 'plan-1',
                bundle_revision_ids: ['bundle-crm'],
                extra_branch_count: 2,
                entitlement: { features: { 'users.limit': 8, 'storage.limit_mb': 30 * 1024 } },
              },
            }),
            plan: Vue.ref(livePlan),
            hasAppliedSubscription: Vue.ref(true),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
          findCadencePrice: (prices: Array<{ cadence: { unit: string; count: number }; amount: unknown }> | undefined, unit: string) => (
            prices?.find(p => p.cadence.unit === unit && p.cadence.count === 1) ?? null
          ),
        },
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
      },
    })
    expect(html).not.toContain('<input')
    expect(html).not.toContain('<select')
    expect(html).toContain('data-testid="setup-capacity-users-value">8 مستخدم</p>')
    expect(html).toContain('data-testid="setup-capacity-storage-value">30 جيجابايت</p>')
    expect(html).toContain('data-testid="setup-capacity-branches-value">2 فرع</p>')
    expect(html).toContain('data-testid="setup-capacity-bundles"')
    expect(html).toContain('إدارة العملاء')
    // 14900 (bundle) + 3*2900 (extra users) + 10*500 (extra storage) + 2*9900 (extra branches) = 48400
    expect(html).toContain('data-sar-minor="48400"')
    expect(html).toContain('data-sar-minor="484000"')
    expect(html).toContain('data-testid="setup-capacity-open-billing"')
    expect(html).toContain('href="/subscription/change"')
    expect(html).not.toContain('setup-capacity-open-subscription')
    expect(html).not.toContain('href="/subscription"')
  })

  it('shows real applied user and extra branch counts without raising them to the plan included counts', async () => {
    const planWithBranches = { ...livePlan, included_users: 5, included_extra_branches: 3 }
    const html = await renderShared(capacityFile, {}, {}, {
      messages: capacityMessages,
      stubs: { ...DEFAULT_STUBS, UButton, SharedSubCard, SharedStatusBadge, SharedErrorState },
      globals: { useHydrated: () => Vue.ref(true) },
      modules: {
        '@/utils/subscription': subscriptionUtils,
        '@/composables/setup/useSetupWizard': {
          useSetupCatalog: () => ({
            isSaas: Vue.ref(true),
            canRead: Vue.ref(true),
            canManage: Vue.ref(true),
            vendorSupport: Vue.ref(false),
            catalog: Vue.ref({ plans: [planWithBranches], bundles: [liveBundle] }),
            subscription: Vue.ref({
              id: 'sub-2',
              revision: 1,
              state: 'active',
              applied: {
                plan_revision_id: 'plan-1',
                bundle_revision_ids: [],
                extra_branch_count: 1,
                entitlement: { features: { 'users.limit': 2, 'storage.limit_mb': 20 * 1024 } },
              },
            }),
            plan: Vue.ref(planWithBranches),
            hasAppliedSubscription: Vue.ref(true),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
          findCadencePrice: (prices: Array<{ cadence: { unit: string; count: number }; amount: unknown }> | undefined, unit: string) => (
            prices?.find(p => p.cadence.unit === unit && p.cadence.count === 1) ?? null
          ),
        },
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
      },
    })
    expect(html).toContain('data-testid="setup-capacity-users-value">2 مستخدم</p>')
    expect(html).toContain('data-testid="setup-capacity-branches-value">1 فرع</p>')
    expect(html).toContain('data-sar-minor="0"')
  })

  it('shows plan included values as read-only when there is no applied subscription, with a /subscription button that emits navigate', async () => {
    const capacityModules = {
      '@/utils/subscription': subscriptionUtils,
      '@/composables/setup/useSetupWizard': {
        useSetupCatalog: () => ({
          isSaas: Vue.ref(true),
          canRead: Vue.ref(true),
          canManage: Vue.ref(true),
          vendorSupport: Vue.ref(false),
          catalog: Vue.ref({ plans: [livePlan], bundles: [liveBundle] }),
          subscription: Vue.ref(null),
          plan: Vue.ref(livePlan),
          hasAppliedSubscription: Vue.ref(false),
          loading: Vue.ref(false),
          failed: Vue.ref(false),
          refetch: vi.fn(),
        }),
        findCadencePrice: (prices: Array<{ cadence: { unit: string; count: number }; amount: unknown }> | undefined, unit: string) => (
          prices?.find(p => p.cadence.unit === unit && p.cadence.count === 1) ?? null
        ),
      },
      '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
    }
    const stubs = { ...DEFAULT_STUBS, UButton, SharedSubCard, SharedStatusBadge, SharedErrorState }
    const html = await renderShared(capacityFile, {}, {}, {
      messages: capacityMessages,
      stubs,
      globals: { useHydrated: () => Vue.ref(true) },
      modules: capacityModules,
    })
    expect(html).not.toContain('<input')
    expect(html).not.toContain('<select')
    expect(html).toContain('data-testid="setup-capacity-users-value">5 مستخدم</p>')
    expect(html).toContain('data-testid="setup-capacity-storage-value">20 جيجابايت</p>')
    expect(html).toContain('data-testid="setup-capacity-branches-value">0 فرع</p>')
    expect(html).toContain('data-testid="setup-capacity-recurring-totals"')
    expect(html).toContain('data-sar-minor="0"')
    expect(html).toContain('data-testid="setup-capacity-open-subscription"')
    expect(html).toContain('href="/subscription"')
    expect(html).not.toContain('setup-capacity-open-billing')
    // Every button or link the step offers: editing the apps, opening subscription settings, skipping and continuing.
    const actions = [...html.matchAll(/<(?:button|a)\b[^>]*>([^<]*)</g)].map(match => match[1])
    expect(actions).toEqual(['تعديل التطبيقات', 'افتح إعدادات الاشتراك', 'تخطَّ', 'حفظ والمتابعة'])

    const onNavigate = vi.fn()
    const comp = loadShared(capacityFile, {
      messages: capacityMessages,
      stubs,
      globals: { useHydrated: () => Vue.ref(true) },
      modules: capacityModules,
    })
    const mounted = mountInteractive(comp, { onNavigate }, stubs)
    await Vue.nextTick()
    try {
      const btn = mounted.byTestId('setup-capacity-open-subscription')!
      expect(btn.props.href).toBe('/subscription')
      ;(btn.props.onClick as () => void)()
      expect(onNavigate).toHaveBeenCalledTimes(1)
    } finally {
      mounted.unmount()
    }
  })
})

describe('the purchase steps for the vendor support account', () => {
  const price = (unit: 'month' | 'year') => ({ cadence: { unit, count: 1 }, amount: { currency: 'SAR', exponent: 2, minor: 100 } })
  const plan = { id: 'plan-1', name: 'Growth', included_users: 5, included_storage_mb: 0, included_extra_branches: 0, prices: [price('month')], user_prices: [], storage_prices: [], extra_branch_prices: [] }
  const addon = { bundleId: 'bundle-crm', appId: 'crm', icon: 'i-lucide-briefcase', labelKey: null, descriptionKey: null, nameAr: 'إدارة العملاء', nameEn: 'CRM', fallbackDescription: '', primaryPrice: price('month'), secondaryPrice: null }
  const SubscriptionSupportNotice = Vue.defineComponent({ setup: () => () => Vue.h('i', { 'data-support-notice': '' }) })
  const step = (file: string, vendorSupport: boolean, applied = false) => renderShared(file, {}, {}, {
    stubs: { ...DEFAULT_STUBS, UButton, SharedSubCard, SharedStatusBadge, SharedErrorState, SubscriptionSupportNotice },
    globals: { useHydrated: () => Vue.ref(true) },
    modules: {
      '@/utils/subscription': subscriptionUtils,
      '@/composables/useAppCards': { useAppCards: () => ({ cards: Vue.ref([]) }) },
      '@/composables/useRailPins': { useRailPins: () => ({ pins: Vue.ref([]), toggle: vi.fn() }) },
      '@/composables/useAvailableAddons': { useAvailableAddons: () => ({ addons: Vue.ref([addon]), loading: Vue.ref(false), failed: Vue.ref(false), refetch: vi.fn() }) },
      '@/composables/setup/useSetupWizard': {
        useSetupCatalog: () => ({
          isSaas: Vue.ref(true), canRead: Vue.ref(true), canManage: Vue.ref(false), vendorSupport: Vue.ref(vendorSupport), catalog: Vue.ref({ plans: [plan], bundles: [] }),
          subscription: Vue.ref(null), plan: Vue.ref(plan), hasAppliedSubscription: Vue.ref(applied), loading: Vue.ref(false), failed: Vue.ref(false), refetch: vi.fn(),
        }),
        findCadencePrice: () => null,
      },
      '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SharedSubCard },
    },
  })

  it('says why on each application, and keeps the ask-your-administrator line for a customer reader', async () => {
    const support = await step(appsFile, true)
    expect(support).toContain('subscription.support.title'); expect(support).not.toContain('subscription.addons.readOnlyHint')
    expect(support).not.toContain('href="/subscription/change'); expect(support).not.toContain('setup.apps.addonsSubtitle')
    const reader = await step(appsFile, false)
    expect(reader).toContain('subscription.addons.readOnlyHint'); expect(reader).toContain('setup.apps.addonsSubtitle')
  })
  it.each([false, true])('says why the capacity cannot be chosen (applied subscription: %s)', async (applied) => {
    const support = await step(capacityFile, true, applied)
    expect(support).toContain('data-support-notice'); expect(support).not.toContain('setup.capacity.existingSubDescription')
    expect(support).not.toContain('setup-capacity-open-billing'); expect(support).toContain('data-testid="setup-capacity-summary"')
    expect(support).not.toContain('setup-capacity-open-subscription')
    const reader = await step(capacityFile, false, applied)
    expect(reader).not.toContain('data-support-notice')
    expect(reader).not.toContain('setup-capacity-open-subscription')
    for (const buying of ['setup.steps.capacity.purpose', 'setup.capacity.noSelectedApps']) { expect(support).not.toContain(buying); expect(reader).toContain(buying) }
    expect(support).not.toContain('setup.capacity.editApps'); expect(reader.includes('setup.capacity.editApps')).toBe(!applied)
  })
})

describe('SetupContactsStep party_kinds & reactive access gating', () => {
  const contactsMessages: Record<string, string> = {
    'setup.steps.contacts.title': 'جهات الاتصال',
    'setup.steps.contacts.purpose': 'أضف عملاءك',
    'setup.steps.contacts.action': 'افتح العملاء',
    'setup.contacts.quickAddTitle': 'إضافة سريعة',
    'setup.contacts.kindLabel': 'نوع العميل',
    'setup.contacts.kindCompany': 'شركة',
    'setup.contacts.kindPerson': 'فرد',
    'setup.contacts.nameLabel': 'اسم العميل',
    'setup.contacts.phoneLabel': 'رقم الجوال',
    'setup.contacts.emailLabel': 'البريد الإلكتروني',
    'setup.contacts.addAction': 'إضافة العميل',
    'setup.contacts.added': 'تمت إضافة {name}',
    'setup.contacts.recentTitle': 'أحدث العملاء',
    'setup.contacts.empty': 'لا عملاء',
    'setup.contacts.outOfPlanTitle': 'خارج الباقة',
    'setup.notes.feature': 'خارج الباقة',
    'setup.channels.goToApps': 'إضافة من التطبيقات',
    'setup.actions.skip': 'تخطَّ',
    'setup.actions.completeStep': 'إتمام الخطوة',
  }

  it('hides the kind toggle, uses a distinct limit=5 preview queryKey, and submits is_company=false when tenant party_kinds is individuals', async () => {
    const mutateAsync = vi.fn().mockResolvedValue({ id: 42, name: 'أحمد' })
    let capturedEnabled: Vue.ComputedRef<boolean> | undefined
    let capturedQueryKey: readonly unknown[] | undefined
    const comp = loadShared(contactsFile, {
      messages: contactsMessages,
      stubs: { ...DEFAULT_STUBS, UButton, UInput, UFormField, SharedSegmentedControl, SharedStatusBadge, SharedSubCard, SharedPageState: pageStateStub },
      globals: {
        useApi: () => ({ $api: vi.fn() }),
        useAccess: () => ({ can: () => true }),
        useHydrated: () => Vue.ref(true),
      },
      modules: {
        '@tanstack/vue-query': {
          useQuery: (opts: { queryKey: readonly unknown[]; enabled: Vue.ComputedRef<boolean> }) => {
            capturedQueryKey = opts.queryKey
            capturedEnabled = opts.enabled
            return { data: Vue.ref({ items: [], total: 0 }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }
          },
        },
        '@liwan/contracts': { CustomerListSchema },
        '@/composables/customers/customerKeys': customerKeysUtils,
        '@/composables/customers/customerPartyKind': partyKindUtils,
        '@/composables/customers/useCustomers': { useCreateCustomer: () => ({ mutateAsync, isPending: Vue.ref(false) }) },
        '@/composables/customers/useCustomerSettings': {
          useCustomerSettings: () => ({ data: Vue.ref({ party_kinds: 'individuals' }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
        },
        '@/utils/formFeedback': { saveErrorMessage: () => 'err' },
      },
    })

    const mounted = mountInteractive(comp, { access: { kind: 'open', to: '/customers' }, isSaas: true }, {
      ...DEFAULT_STUBS, UButton, UInput, UFormField, SharedSegmentedControl, SharedStatusBadge, SharedSubCard, SharedPageState: pageStateStub,
    })
    await Vue.nextTick()
    try {
      expect(capturedEnabled?.value).toBe(true)
      expect(capturedQueryKey).toEqual(['customers', 'list', { q: '', archived: false, page: 1, limit: 5 }])
      expect(customerKeysUtils.isCustomerListing({ queryKey: capturedQueryKey! })).toBe(true)
      expect(mounted.byTestId('setup-contacts-kind')).toBeUndefined()
      const nameInput = mounted.byTestId('setup-contacts-name')!
      ;(nameInput.props.onInput as (e: { target: { value: string } }) => void)({ target: { value: 'أحمد' } })
      await Vue.nextTick()
      const form = mounted.byTestId('setup-contacts-form')!
      await (form.props.onSubmit as (e: { preventDefault: () => void }) => Promise<void>)({ preventDefault: () => {} })
      expect(mutateAsync).toHaveBeenCalledWith({ name: 'أحمد', is_company: false })
    } finally {
      mounted.unmount()
    }
  })

  it('keeps the customer list query disabled when access is not open', async () => {
    let capturedEnabled: Vue.ComputedRef<boolean> | undefined
    let settingsEnabled: Vue.ComputedRef<boolean> | undefined
    await renderShared(contactsFile, { access: { kind: 'feature' }, isSaas: true }, {}, {
      messages: contactsMessages,
      stubs: { ...DEFAULT_STUBS, UButton, UInput, UFormField, SharedSegmentedControl, SharedStatusBadge, SharedSubCard, SharedPageState: pageStateStub },
      globals: {
        useApi: () => ({ $api: vi.fn() }),
        useAccess: () => ({ can: () => true }),
        useHydrated: () => Vue.ref(true),
      },
      modules: {
        '@tanstack/vue-query': {
          useQuery: (opts: { enabled: Vue.ComputedRef<boolean> }) => {
            capturedEnabled = opts.enabled
            return { data: Vue.ref(undefined), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }
          },
        },
        '@liwan/contracts': { CustomerListSchema },
        '@/composables/customers/customerKeys': customerKeysUtils,
        '@/composables/customers/customerPartyKind': partyKindUtils,
        '@/composables/customers/useCustomers': { useCreateCustomer: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }) },
        '@/composables/customers/useCustomerSettings': {
          useCustomerSettings: (enabled: Vue.ComputedRef<boolean>) => {
            settingsEnabled = enabled
            return { data: Vue.ref(undefined), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }
          },
        },
        '@/utils/formFeedback': { saveErrorMessage: () => 'err' },
      },
    })
    expect(capturedEnabled?.value).toBe(false)
    expect(settingsEnabled?.value).toBe(false)
  })
})
