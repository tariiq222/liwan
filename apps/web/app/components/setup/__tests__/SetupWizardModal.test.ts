import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { SETUP_STEP_KEYS, SetupProgressSchema, type SetupOutcome, type SetupStepKey } from '@liwan/contracts'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as setupSteps from '../../../composables/setup/setupSteps'
import * as subscriptionUtils from '../../../utils/subscription'

const modalFile = resolve(import.meta.dirname, '../SetupWizardModal.vue')
const capacityFile = resolve(import.meta.dirname, '../SetupCapacityStep.vue')
const appsFile = resolve(import.meta.dirname, '../SetupAppsStep.vue')

const UModal = Vue.defineComponent({
  inheritAttrs: false,
  props: { open: { type: Boolean, default: false }, title: { type: String, default: '' } },
  setup: (props, { slots }) => () => (props.open ? Vue.h('div', { role: 'dialog', 'aria-label': props.title }, slots.content?.()) : null),
})
const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: String, default: '' }, label: { type: String, default: '' }, disabled: { type: Boolean, default: false } },
  setup: (props, { attrs }) => () => Vue.h(props.to ? 'a' : 'button', { ...attrs, href: props.to || undefined, disabled: props.to ? undefined : props.disabled || undefined }, props.label),
})
const UCheckbox = Vue.defineComponent({
  props: { modelValue: { type: Boolean, default: false }, disabled: { type: Boolean, default: false } },
  setup: props => () => Vue.h('input', { type: 'checkbox', checked: props.modelValue, disabled: props.disabled }),
})
const UInputNumber = Vue.defineComponent({
  props: { modelValue: { type: Number, default: 1 }, min: { type: Number, default: 0 } },
  setup: props => () => Vue.h('input', { type: 'number', value: props.modelValue, min: props.min }),
})
const USelect = Vue.defineComponent({
  props: { modelValue: { type: [Number, String], default: '' }, items: { type: Array, default: () => [] } },
  setup: props => () => Vue.h('select', { value: props.modelValue }, (props.items as Array<{ value: unknown; label: string }>).map(item => Vue.h('option', { value: item.value }, item.label))),
})
const SharedProgress = Vue.defineComponent({ props: { value: { type: Number, default: 0 } }, setup: props => () => Vue.h('i', { 'data-progress': props.value }) })
const SharedStatusBadge = Vue.defineComponent({ props: { label: { type: String, default: '' }, tone: { type: String, default: '' } }, setup: props => () => Vue.h('span', { 'data-badge': props.tone }, props.label) })
const SharedSubCard = Vue.defineComponent({ setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
const SharedSegmentedControl = Vue.defineComponent({ props: { modelValue: { type: String, default: '' } }, setup: props => () => Vue.h('div', { 'data-segmented': props.modelValue }) })
const SharedErrorState = Vue.defineComponent({ props: { title: { type: String, default: '' } }, setup: props => () => Vue.h('div', props.title) })
const Marker = (id: string) => Vue.defineComponent({ setup: () => () => Vue.h('div', { 'data-testid': id }) })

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
        useChangeSetupProgress: () => ({ mutate: vi.fn(), isPending: Vue.ref(false), isError: Vue.ref(false) }),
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

  it('renders all 7 steps in order (with capacity right after apps) and mounts the active step panel', async () => {
    const { html } = await renderModal({ view: 'step', activeStep: 'capacity' })
    expect(html).toContain('data-testid="setup-wizard-rail"')
    const positions = SETUP_STEP_KEYS.map(key => html.indexOf(`data-testid="setup-rail-${key}"`))
    expect(positions.every(pos => pos >= 0)).toBe(true)
    expect(positions).toEqual([...positions].sort((a, b) => a - b))
    expect(html).toContain('data-testid="step-capacity-stub"')
  })

  it('renders the completion view when view is complete', async () => {
    const { html } = await renderModal({ view: 'complete' })
    expect(html).toContain('data-testid="complete-stub"')
  })
})

describe('SetupAppsStep & SetupCapacityStep commercial modes (R8 & live pricing)', () => {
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
        '@/composables/setup/useSetupCatalog': {},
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
          useSetupWizard: () => ({ selectedBundleIds: Vue.ref([]), toggleBundle: vi.fn() }),
          findCadencePrice: () => null,
        },
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: Marker('sar') },
      },
    })
    expect(html).not.toContain('setup-apps-addons')
  })

  it('renders non-SaaS calm informational card on SetupCapacityStep with zero pricing (R8)', async () => {
    const html = await renderShared(capacityFile, {}, {}, {
      messages: {
        'setup.steps.capacity.title': 'السعة والموارد',
        'setup.steps.capacity.purpose': 'حدّد السعة',
        'setup.capacity.nonSaasTitle': 'السعة تُدار محليًا',
        'setup.capacity.nonSaasDescription': 'دون باقات سحابية.',
        'setup.actions.skip': 'تخطَّ',
        'setup.actions.continue': 'حفظ والمتابعة',
      },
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
        '@/components/setup/SetupSarAmount.vue': { __esModule: true, default: Marker('sar') },
      },
    })
    expect(html).toContain('data-testid="setup-capacity-non-saas"')
    expect(html).toContain('السعة تُدار محليًا')
    expect(html).not.toContain('setup-capacity-summary')
  })

  it('renders live monthly & yearly prices with SAR symbol, 14-day trial badge, 0 due today, and start-trial CTA in SaaS', async () => {
    const SarStub = Vue.defineComponent({
      props: { minor: { type: Number, required: true }, period: { type: String, default: '' } },
      setup: props => () => Vue.h('span', { 'data-sar-minor': props.minor }, `${props.minor}${props.period ? ` ${props.period}` : ''}`),
    })
    const html = await renderShared(capacityFile, {}, {}, {
      messages: {
        'setup.steps.capacity.title': 'السعة والموارد',
        'setup.steps.capacity.purpose': 'حدّد السعة',
        'setup.pricing.trialBadge': 'تجربة مجانية {days} يومًا',
        'setup.pricing.monthly': 'شهري',
        'setup.pricing.yearly': 'سنوي',
        'setup.pricing.perMonth': '/ شهريًا',
        'setup.pricing.perYear': '/ سنويًا',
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
        'setup.capacity.dueToday': 'المستحق اليوم',
        'setup.capacity.freeDuringTrial': 'مجانًا طوال فترة التجربة ({days} يومًا)',
        'setup.capacity.afterTrial': 'بعد التجربة',
        'setup.capacity.startTrial': 'ابدأ التجربة المجانية ({days} يومًا)',
        'setup.actions.skip': 'تخطَّ',
        'setup.actions.continue': 'حفظ والمتابعة',
      },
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
            subscription: Vue.ref(null),
            plan: Vue.ref(livePlan),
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
    // Live trial days badge from catalog
    expect(html).toContain('تجربة مجانية 14 يومًا')
    // Unit prices (monthly & yearly) from catalog
    expect(html).toContain('data-sar-minor="2900"')
    expect(html).toContain('data-sar-minor="29000"')
    expect(html).toContain('data-sar-minor="9900"')
    expect(html).toContain('data-sar-minor="99000"')
    // Due today is 0 during trial
    expect(html).toContain('data-testid="setup-capacity-due-today"')
    expect(html).toContain('data-sar-minor="0"')
    // Combined monthly total: 14900 (CRM) + 1*2900 (extra user) + 10*500 (10 GB extra) + 1*9900 (extra branch) = 32700
    expect(html).toContain('data-sar-minor="32700"')
    // Combined yearly total: 149000 + 29000 + 50000 + 99000 = 327000
    expect(html).toContain('data-sar-minor="327000"')
    // Start trial CTA present
    expect(html).toContain('data-testid="setup-capacity-start-trial"')
  })
})
