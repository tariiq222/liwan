import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { CustomerListSchema, SETUP_STEP_KEYS, SetupProgressSchema, type SetupOutcome, type SetupProgressChange, type SetupStepKey } from '@liwan/contracts'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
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
  const byTestId = (id: string) => nodes.find(node => node.props['data-testid'] === id)
  return { nodes, byTestId, unmount: () => app.unmount() }
}

const UModal = Vue.defineComponent({
  inheritAttrs: false,
  props: { open: { type: Boolean, default: false }, title: { type: String, default: '' } },
  setup: (props, { slots }) => () => (props.open ? Vue.h('div', { role: 'dialog', 'aria-label': props.title }, slots.content?.()) : null),
})
const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: [String, Object], default: '' }, label: { type: String, default: '' }, disabled: { type: Boolean, default: false }, type: { type: String, default: 'button' } },
  setup: (props, { attrs }) => () => {
    const href = typeof props.to === 'string'
      ? props.to
      : props.to && typeof props.to === 'object'
        ? `${(props.to as { path?: string }).path ?? ''}${(props.to as { query?: Record<string, string> }).query ? `?${new URLSearchParams((props.to as { query?: Record<string, string> }).query).toString()}` : ''}`
        : ''
    return Vue.h(href ? 'a' : 'button', { ...attrs, type: href ? undefined : props.type, href: href || undefined, disabled: href ? undefined : props.disabled || undefined }, props.label)
  },
})
const UCheckbox = Vue.defineComponent({
  props: { modelValue: { type: Boolean, default: false }, disabled: { type: Boolean, default: false } },
  setup: props => () => Vue.h('input', { type: 'checkbox', checked: props.modelValue, disabled: props.disabled }),
})
const UInput = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: String, default: '' }, disabled: { type: Boolean, default: false } },
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('input', { ...attrs, value: props.modelValue, disabled: props.disabled, onInput: (e: { target: { value: string } }) => emit('update:modelValue', e.target.value) }),
})
const UInputNumber = Vue.defineComponent({
  props: { modelValue: { type: Number, default: 1 }, min: { type: Number, default: 0 }, disabled: { type: Boolean, default: false } },
  setup: props => () => Vue.h('input', { type: 'number', value: props.modelValue, min: props.min, disabled: props.disabled }),
})
const USelect = Vue.defineComponent({
  props: { modelValue: { type: [Number, String], default: '' }, items: { type: Array, default: () => [] }, disabled: { type: Boolean, default: false } },
  setup: props => () => Vue.h('select', { value: props.modelValue, disabled: props.disabled }, (props.items as Array<{ value: unknown; label: string }>).map(item => Vue.h('option', { value: item.value }, item.label))),
})
const UFormField = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const UAvatar = Vue.defineComponent({ setup: () => () => Vue.h('span') })
const SharedFileField = Vue.defineComponent({ setup: () => () => Vue.h('input', { type: 'file' }) })
const SharedPageState = Vue.defineComponent({
  props: { loading: { type: Boolean, default: false }, error: { type: [Object, Boolean, String], default: null } },
  emits: ['retry'],
  setup: (props, { slots }) => () => (props.error ? Vue.h('div', { 'data-testid': 'page-state-error' }) : slots.default?.()),
})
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

async function renderModal(opts: {
  allowed?: boolean
  open?: boolean
  view?: 'welcome' | 'step' | 'complete'
  activeStep?: SetupStepKey
  progress?: ReturnType<typeof makeProgress> | null
  isPending?: boolean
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
  }
  const html = await renderShared(modalFile, {}, {}, {
    messages: modalMessages,
    stubs: { ...DEFAULT_STUBS, UModal, UButton, SharedProgress },
    globals: {
      useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1, name: 'شركة المدار' }, capabilities: ['settings.company.manage'], is_root_company: true, commercial: { mode: 'saas' } }) }),
      useBranding: () => ({ branding: Vue.ref({ name: 'شركة المدار' }) }),
      useRoute: () => ({ path: '/', fullPath: '/' }),
      useHydrated: () => Vue.ref(true),
    },
    modules: {
      '@liwan/contracts': { SETUP_STEP_KEYS },
      '@/composables/setup/setupSteps': { ...setupSteps, canUseSetup: () => opts.allowed ?? true },
      '@/composables/setup/useSetupProgress': {
        useSetupProgress: () => ({ data: Vue.ref(opts.progress === undefined ? makeProgress(['done', null, null, null, null, null, null]) : (opts.progress ?? undefined)) }),
        useChangeSetupProgress: () => ({ mutate: vi.fn(), reset: vi.fn(), isPending: Vue.ref(opts.isPending ?? false), isError: Vue.ref(false) }),
      },
      '@/composables/setup/useSetupWizard': { useSetupWizard: () => wizard, isSetupSaas: () => true },
      '@/components/setup/SetupWelcomeView.vue': { __esModule: true, default: Marker('welcome-stub') },
      '@/components/setup/SetupCompleteView.vue': { __esModule: true, default: Marker('complete-stub') },
      '@/components/setup/SetupCompanyStep.vue': { __esModule: true, default: Marker('step-company-stub') },
      '@/components/setup/SetupAppsStep.vue': { __esModule: true, default: Marker('step-apps-stub') },
      '@/components/setup/SetupCapacityStep.vue': { __esModule: true, default: Marker('step-capacity-stub') },
      '@/components/setup/SetupAccessStep.vue': { __esModule: true, default: Marker('step-access-stub') },
      '@/components/setup/SetupTeamStep.vue': { __esModule: true, default: Marker('step-team-stub') },
      '@/components/setup/SetupChannelsStep.vue': { __esModule: true, default: Marker('step-channels-stub') },
      '@/components/setup/SetupContactsStep.vue': { __esModule: true, default: Marker('step-contacts-stub') },
    },
  })
  return { html, wizard }
}

describe('SetupWizardModal', () => {
  it('renders nothing when the user cannot use setup or the wizard is closed', async () => {
    expect((await renderModal({ allowed: false })).html).not.toContain('setup-wizard-modal')
    expect((await renderModal({ progress: makeProgress(['done'], '2026-12-18T10:00:00Z') })).html).not.toContain('setup-wizard-modal')
  })

  it('renders the welcome view on first entry', async () => {
    const { html } = await renderModal({ view: 'welcome' })
    expect(html).toContain('data-testid="setup-wizard-modal"')
    expect(html).toContain('data-testid="welcome-stub"')
    expect(html).not.toContain('setup-wizard-rail')
  })

  it('renders all 7 steps in order (with capacity right after apps) and disables rail buttons while pending', async () => {
    const { html } = await renderModal({ view: 'step', activeStep: 'capacity', isPending: true })
    expect(html).toContain('data-testid="setup-wizard-rail"')
    const positions = SETUP_STEP_KEYS.map(key => html.indexOf(`data-testid="setup-rail-${key}"`))
    expect(positions.every(pos => pos >= 0)).toBe(true)
    expect(positions).toEqual([...positions].sort((a, b) => a - b))
    expect(html).toContain('data-testid="step-capacity-stub"')
    expect(html).toMatch(/<button[^>]*disabled[^>]*data-testid="setup-rail-company"|<button[^>]*data-testid="setup-rail-company"[^>]*disabled/)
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
    const goToStep = vi.fn((step: SetupStepKey) => { activeStep.value = step })
    const goNext = vi.fn()
    const closeWizard = vi.fn(() => { open.value = false })

    let emitCompanyDone: (() => void) | undefined
    let emitCompleteFinish: (() => void) | undefined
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
        return () => Vue.h('div', { 'data-testid': 'complete-stub' })
      },
    })

    const comp = loadShared(modalFile, {
      messages: modalMessages,
      stubs: { ...DEFAULT_STUBS, UModal, UButton, SharedProgress },
      globals: {
        useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1, name: 'شركة المدار' }, capabilities: ['settings.company.manage'], is_root_company: true, commercial: { mode: 'saas' } }) }),
        useBranding: () => ({ branding: Vue.ref({ name: 'شركة المدار' }) }),
        useRoute: () => ({ path: '/', fullPath: '/' }),
        useHydrated: () => Vue.ref(true),
      },
      modules: {
        '@liwan/contracts': { SETUP_STEP_KEYS },
        '@/composables/setup/setupSteps': { ...setupSteps, canUseSetup: () => true },
        '@/composables/setup/useSetupProgress': {
          useSetupProgress: () => ({ data: Vue.ref(makeProgress(['done', 'done', 'done', 'done', 'done', 'done', null])) }),
          useChangeSetupProgress: () => ({ mutate, reset, isPending, isError: Vue.ref(true) }),
        },
        '@/composables/setup/useSetupWizard': {
          useSetupWizard: () => ({ open, view, activeStep, closeWizard, startWizard: vi.fn(), goToStep, goNext, goPrev: vi.fn(), maybeAutoOpen: vi.fn() }),
          isSetupSaas: () => true,
        },
        '@/components/setup/SetupWelcomeView.vue': { __esModule: true, default: Marker('welcome-stub') },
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

    const mounted = mountInteractive(comp, {}, { ...DEFAULT_STUBS, UModal, UButton, SharedProgress })
    await Vue.nextTick()
    try {
      // Clicking another rail button clears stale errors via change.reset() and switches step.
      const appsRail = mounted.byTestId('setup-rail-apps')!
      ;(appsRail.props.onClick as () => void)()
      expect(reset).toHaveBeenCalledTimes(1)
      expect(goToStep).toHaveBeenCalledWith('apps')

      // While pending, rail click is ignored.
      isPending.value = true
      await Vue.nextTick()
      ;(appsRail.props.onClick as () => void)()
      expect(goToStep).toHaveBeenCalledTimes(1)

      // Mark step done -> server returns complete=true -> transitions to complete view.
      isPending.value = false
      activeStep.value = 'company'
      await Vue.nextTick()
      emitCompanyDone!()
      await Vue.nextTick()
      expect(mutate).toHaveBeenCalledWith({ step: 'company', outcome: 'done' }, expect.any(Object))
      expect(view.value).toBe('complete')

      // Clicking finish sends { closed: true } and closes modal.
      emitCompleteFinish!()
      await Vue.nextTick()
      expect(mutate).toHaveBeenCalledWith({ closed: true }, expect.any(Object))
      expect(closeWizard).toHaveBeenCalled()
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
        stubs: { ...DEFAULT_STUBS, UButton, UInput, UFormField, UAvatar, SharedFileField, SharedPageState },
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
    'setup.steps.capacity.holder': 'مسؤول الاشتراك',
    'setup.notes.permissionHolder': 'يكملها {holder}',
    'setup.capacity.nonSaasTitle': 'السعة تُدار محليًا',
    'setup.capacity.nonSaasDescription': 'دون باقات سحابية.',
    'setup.capacity.existingSubTitle': 'اشتراكك مفعّل حاليًا',
    'setup.capacity.existingSubDescription': 'يمكنك تعديل الاشتراك.',
    'setup.capacity.openBilling': 'تعديل الاشتراك',
    'setup.pricing.trialBadge': 'تجربة مجانية {days} يومًا',
    'setup.pricing.monthly': 'شهري',
    'setup.pricing.yearly': 'سنوي',
    'setup.pricing.perMonth': '/ شهريًا',
    'setup.pricing.perYear': '/ سنويًا',
    'subscription.sectionError': 'تعذّر التحميل',
    'subscription.change.empty': 'لا توجد باقات',
    'subscription.change.users': 'المستخدمون',
    'subscription.change.included': 'مضمَّن {count}',
    'subscription.change.usersCapNote': 'حد 100',
    'subscription.change.storage': 'التخزين',
    'subscription.change.gib': 'جيجابايت',
    'subscription.change.storageIncluded': 'مضمَّن',
    'subscription.change.perStorageNone': 'ضمن المشمول',
    'subscription.change.branches': 'الفروع الإضافية',
    'subscription.change.includedBranches': 'لا فروع | فرع واحد | فرعان | {count} فروع | {count} فرعًا | {count} فرع',
    'subscription.change.cadence': 'دورة الفوترة',
    'setup.capacity.perExtraUserMonth': '/ مستخدم شهريًا',
    'setup.capacity.perExtraUserYear': '/ مستخدم سنويًا',
    'setup.capacity.storageIncludedHint': 'مضمَّن: {gb} {unit}',
    'setup.capacity.perExtraBranchMonth': '/ فرع شهريًا',
    'setup.capacity.perExtraBranchYear': '/ فرع سنويًا',
    'setup.capacity.summaryTitle': 'ملخص التطبيقات والسعة',
    'setup.capacity.editApps': 'تعديل التطبيقات',
    'setup.capacity.noSelectedApps': 'لا تطبيقات مختارة',
    'setup.capacity.dueToday': 'المستحق اليوم',
    'setup.capacity.freeDuringTrial': 'مجانًا طوال فترة التجربة ({days} يومًا)',
    'setup.capacity.afterTrial': 'بعد التجربة',
    'setup.capacity.estimatedTotal': 'الإجمالي التقديري',
    'setup.capacity.startTrial': 'ابدأ التجربة المجانية ({days} يومًا)',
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
      stubs: { ...DEFAULT_STUBS, UButton, UCheckbox, SharedStatusBadge, SharedErrorState },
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
            catalog: Vue.ref(null),
            trialDays: Vue.ref(0),
            hasAppliedSubscription: Vue.ref(false),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
          useSetupWizard: () => ({ selectedBundleIds: Vue.ref([]), trialStarted: Vue.ref(false), toggleBundle: vi.fn() }),
          findCadencePrice: () => null,
        },
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
      },
    })
    expect(html).not.toContain('setup-apps-addons')
  })

  it('renders /subscription/change?add=<bundleId> links instead of dead checkboxes when a subscription is already applied', async () => {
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
      stubs: { ...DEFAULT_STUBS, UButton, UCheckbox, SharedStatusBadge, SharedErrorState },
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
            catalog: Vue.ref({ plans: [livePlan], bundles: [liveBundle] }),
            trialDays: Vue.ref(14),
            hasAppliedSubscription: Vue.ref(true),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
          useSetupWizard: () => ({ selectedBundleIds: Vue.ref([]), trialStarted: Vue.ref(false), toggleBundle: vi.fn() }),
          findCadencePrice: (prices: Array<{ cadence: { unit: string; count: number }; amount: unknown }> | undefined, unit: string) => (
            prices?.find(p => p.cadence.unit === unit && p.cadence.count === 1) ?? null
          ),
        },
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
      },
    })
    expect(html).toContain('data-testid="setup-apps-upgrade-list"')
    expect(html).not.toContain('data-testid="setup-apps-trial-selector"')
    expect(html).not.toContain('type="checkbox"')
    expect(html).toContain('href="/subscription/change?add=bundle-crm"')
    expect(html).toContain('data-sar-minor="14900"')
    expect(html).toContain('data-sar-minor="149000"')
  })

  it('renders non-SaaS calm informational card on SetupCapacityStep with zero pricing (R8)', async () => {
    const html = await renderShared(capacityFile, {}, {}, {
      messages: capacityMessages,
      stubs: { ...DEFAULT_STUBS, UButton, UInputNumber, USelect, SharedSubCard, SharedStatusBadge, SharedSegmentedControl, SharedErrorState },
      globals: { useHydrated: () => Vue.ref(true) },
      modules: {
        '@tanstack/vue-query': { useQueryClient: () => ({ invalidateQueries: vi.fn() }) },
        '@/utils/subscription': subscriptionUtils,
        '@/composables/useSubscription': { useSubscriptionApi: () => ({ startTrial: vi.fn() }) },
        '@/composables/setup/useSetupWizard': {
          useSetupCatalog: () => ({
            isSaas: Vue.ref(false),
            canRead: Vue.ref(false),
            canManage: Vue.ref(false),
            catalog: Vue.ref(null),
            subscription: Vue.ref(null),
            plan: Vue.ref(null),
            hasAppliedSubscription: Vue.ref(false),
            trialDays: Vue.ref(0),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
          useSetupWizard: () => ({
            selectedBundleIds: Vue.ref([]),
            requestedUsers: Vue.ref(null),
            requestedStorageMb: Vue.ref(null),
            requestedExtraBranches: Vue.ref(null),
            billingCadence: Vue.ref<'month' | 'year'>('month'),
            trialStarted: Vue.ref(false),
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
        stubs: { ...DEFAULT_STUBS, UButton, UInputNumber, USelect, SharedSubCard, SharedStatusBadge, SharedSegmentedControl, SharedErrorState },
        globals: { useHydrated: () => Vue.ref(true) },
        modules: {
          '@tanstack/vue-query': { useQueryClient: () => ({ invalidateQueries: vi.fn() }) },
          '@/utils/subscription': subscriptionUtils,
          '@/composables/useSubscription': { useSubscriptionApi: () => ({ startTrial: vi.fn() }) },
          '@/composables/setup/useSetupWizard': {
            useSetupCatalog: () => ({
              isSaas: Vue.ref(true),
              canRead: Vue.ref(true),
              canManage: Vue.ref(true),
              catalog: Vue.ref(failed ? null : { plans: [], bundles: [] }),
              subscription: Vue.ref(null),
              plan: Vue.ref(null),
              hasAppliedSubscription: Vue.ref(false),
              trialDays: Vue.ref(0),
              loading: Vue.ref(false),
              failed: Vue.ref(failed),
              refetch: vi.fn(),
            }),
            useSetupWizard: () => ({
              selectedBundleIds: Vue.ref([]),
              requestedUsers: Vue.ref(null),
              requestedStorageMb: Vue.ref(null),
              requestedExtraBranches: Vue.ref(null),
              billingCadence: Vue.ref<'month' | 'year'>('month'),
              trialStarted: Vue.ref(false),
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

  it('includes applied bundle_revision_ids in totals when a subscription is already applied', async () => {
    const html = await renderShared(capacityFile, {}, {}, {
      messages: capacityMessages,
      stubs: { ...DEFAULT_STUBS, UButton, UInputNumber, USelect, SharedSubCard, SharedStatusBadge, SharedSegmentedControl, SharedErrorState },
      globals: { useHydrated: () => Vue.ref(true) },
      modules: {
        '@tanstack/vue-query': { useQueryClient: () => ({ invalidateQueries: vi.fn() }) },
        '@/utils/subscription': subscriptionUtils,
        '@/composables/useSubscription': { useSubscriptionApi: () => ({ startTrial: vi.fn() }) },
        '@/composables/setup/useSetupWizard': {
          useSetupCatalog: () => ({
            isSaas: Vue.ref(true),
            canRead: Vue.ref(true),
            canManage: Vue.ref(true),
            catalog: Vue.ref({ plans: [livePlan], bundles: [liveBundle] }),
            subscription: Vue.ref({
              id: 'sub-1',
              revision: 2,
              state: 'trialing',
              applied: {
                plan_revision_id: 'plan-1',
                bundle_revision_ids: ['bundle-crm'],
                extra_branch_count: 0,
                entitlement: { features: { 'users.limit': 5, 'storage.limit_mb': 20 * 1024 } },
              },
            }),
            plan: Vue.ref(livePlan),
            hasAppliedSubscription: Vue.ref(true),
            trialDays: Vue.ref(14),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
          useSetupWizard: () => ({
            selectedBundleIds: Vue.ref([]),
            requestedUsers: Vue.ref(null),
            requestedStorageMb: Vue.ref(null),
            requestedExtraBranches: Vue.ref(null),
            billingCadence: Vue.ref<'month' | 'year'>('month'),
            trialStarted: Vue.ref(false),
          }),
          findCadencePrice: (prices: Array<{ cadence: { unit: string; count: number }; amount: unknown }> | undefined, unit: string) => (
            prices?.find(p => p.cadence.unit === unit && p.cadence.count === 1) ?? null
          ),
        },
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
      },
    })
    expect(html).toContain('data-testid="setup-capacity-bundles"')
    expect(html).toContain('إدارة العملاء')
    expect(html).toContain('data-sar-minor="14900"')
    expect(html).toContain('data-sar-minor="149000"')
    expect(html).not.toContain('data-testid="setup-capacity-start-trial"')
  })

  it('submits exact startTrial payload, honors busy guard, and filters cadences to fullyPriced only', async () => {
    const startTrial = vi.fn().mockResolvedValue({ order: { id: 'ord-1' } })
    const refreshNuxtData = vi.fn().mockResolvedValue(undefined)
    const invalidateQueries = vi.fn().mockResolvedValue(undefined)
    const trialStarted = Vue.ref(false)
    const busyProp = Vue.ref(true)
    const monthOnlyPlan = {
      ...livePlan,
      // Omit yearly user_prices so only monthly is fullyPriced.
      user_prices: [{ cadence: { unit: 'month' as const, count: 1 }, amount: sar(2900) }],
    }

    const comp = loadShared(capacityFile, {
      messages: capacityMessages,
      stubs: { ...DEFAULT_STUBS, UButton, UInputNumber, USelect, SharedSubCard, SharedStatusBadge, SharedSegmentedControl, SharedErrorState },
      globals: { useHydrated: () => Vue.ref(true), refreshNuxtData },
      modules: {
        '@tanstack/vue-query': { useQueryClient: () => ({ invalidateQueries }) },
        '@/utils/subscription': subscriptionUtils,
        '@/composables/useSubscription': { useSubscriptionApi: () => ({ startTrial }) },
        '@/composables/setup/useSetupWizard': {
          useSetupCatalog: () => ({
            isSaas: Vue.ref(true),
            canRead: Vue.ref(true),
            canManage: Vue.ref(true),
            catalog: Vue.ref({ plans: [monthOnlyPlan], bundles: [liveBundle] }),
            subscription: Vue.ref(null),
            plan: Vue.ref(monthOnlyPlan),
            hasAppliedSubscription: Vue.ref(false),
            trialDays: Vue.ref(14),
            loading: Vue.ref(false),
            failed: Vue.ref(false),
            refetch: vi.fn(),
          }),
          useSetupWizard: () => ({
            selectedBundleIds: Vue.ref(['bundle-crm']),
            requestedUsers: Vue.ref(6),
            requestedStorageMb: Vue.ref(30 * 1024),
            requestedExtraBranches: Vue.ref(1),
            billingCadence: Vue.ref<'month' | 'year'>('year'),
            trialStarted,
          }),
          findCadencePrice: (prices: Array<{ cadence: { unit: string; count: number }; amount: unknown }> | undefined, unit: string) => (
            prices?.find(p => p.cadence.unit === unit && p.cadence.count === 1) ?? null
          ),
        },
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: SarStub },
      },
    })

    const doneSpy = vi.fn()
    const wrapper = Vue.defineComponent({
      setup: () => () => Vue.h(comp, { busy: busyProp.value, onDone: doneSpy }),
    })
    const mounted = mountInteractive(wrapper, {}, { ...DEFAULT_STUBS, UButton, UInputNumber, USelect, SharedSubCard, SharedStatusBadge, SharedSegmentedControl, SharedErrorState })
    await Vue.nextTick()
    try {
      const startBtn = mounted.byTestId('setup-capacity-start-trial')!
      // While busy=true, clicking Start Trial is blocked.
      expect(startBtn.props.disabled).toBe(true)
      ;(startBtn.props.onClick as () => void)()
      expect(startTrial).not.toHaveBeenCalled()

      // When idle, billingCadence snapped from incomplete 'year' to fullyPriced 'month' and submits exact payload.
      busyProp.value = false
      await Vue.nextTick()
      expect(startBtn.props.disabled).toBeFalsy()
      await (startBtn.props.onClick as () => Promise<void>)()
      expect(startTrial).toHaveBeenCalledWith({
        kind: 'new',
        plan_revision_id: 'plan-1',
        bundle_revision_ids: ['bundle-crm'],
        cadence: { unit: 'month', count: 1 },
        requested_extra_branches: 1,
        requested_users: 6,
        requested_storage_mb: 30 * 1024,
        expected_subscription_revision: 0,
      })
      expect(trialStarted.value).toBe(true)
      expect(doneSpy).toHaveBeenCalledTimes(1)
    } finally {
      mounted.unmount()
    }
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
      stubs: { ...DEFAULT_STUBS, UButton, UInput, UFormField, SharedSegmentedControl, SharedStatusBadge, SharedSubCard, SharedPageState },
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
      ...DEFAULT_STUBS, UButton, UInput, UFormField, SharedSegmentedControl, SharedStatusBadge, SharedSubCard, SharedPageState,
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
      stubs: { ...DEFAULT_STUBS, UButton, UInput, UFormField, SharedSegmentedControl, SharedStatusBadge, SharedSubCard, SharedPageState },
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
