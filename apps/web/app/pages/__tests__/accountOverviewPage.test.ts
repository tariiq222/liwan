import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { personalEmptyStatusKey } from '../../utils/personalEmptyStatus'

const file = resolve(import.meta.dirname, '../account/index.vue')
const summaryCardFile = resolve(import.meta.dirname, '../../components/account/PersonalSummaryCard.vue')
const passthrough = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })

const SharedIdentityCard = Vue.defineComponent({
  inheritAttrs: false,
  props: { id: Number, name: String, subtitle: String },
  setup: (props, { slots }) => () => Vue.h('section', { 'data-testid': 'identity-card', 'data-name': props.name, 'data-subtitle': props.subtitle ?? '' }, [
    Vue.h('p', props.name),
    Vue.h('p', props.subtitle ?? ''),
    slots.badge ? Vue.h('div', { 'data-testid': 'identity-badge' }, slots.badge()) : null,
    slots.actions ? Vue.h('div', { 'data-testid': 'identity-actions' }, slots.actions()) : null,
  ]),
})

const SharedRecordSection = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: String, description: String, variant: String },
  setup: (props, { attrs, slots }) => () => Vue.h('section', { ...attrs, 'data-title': props.title ?? '', 'data-description': props.description ?? '' }, slots.default?.()),
})

const PersonalSummaryCard = Vue.defineComponent({
  inheritAttrs: false,
  props: { entry: { type: Object, required: true }, customize: Boolean },
  setup: props => () => Vue.h('article', { 'data-card-id': (props.entry as { id: string }).id, 'data-customize': String(Boolean(props.customize)) }),
})

const SharedPageHeader = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: String, description: String },
  setup: (props, { slots }) => () => Vue.h('header', [Vue.h('h1', props.title), slots.actions?.()]),
})

const SharedEmptyState = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: String, description: String },
  setup: props => () => Vue.h('div', { 'data-testid': 'account-empty' }, props.title),
})

const messages = {
  'nav.account': 'الخدمة الذاتية',
  'account.subtitle': 'بياناتك وخدماتك الوظيفية في مكان واحد',
  'account.viewProfile': 'عرض ملفي الوظيفي',
  'account.customize': 'ترتيب البطاقات',
  'account.finishCustomize': 'تم الترتيب',
  'account.settings': 'إعدادات حسابي',
  'account.noServices': 'لا توجد خدمات شخصية متاحة لحسابك حاليًا',
  'account.noServicesHint': 'يمكنك إدارة إعدادات حسابك.',
  'account.otherServices': 'خدمات أخرى',
  'account.otherServicesHint': 'لا توجد عناصر نشطة حاليًا — يمكنك فتح أي خدمة للاطلاع على تفاصيلها.',
  'account.emptyPay': 'لا توجد قسائم راتب معتمدة بعد',
  'account.emptyRequests': 'لا توجد طلبات مفتوحة حاليًا',
  'account.emptyInsurance': 'لا توجد وثيقة مسجّلة',
  'account.emptyAssets': 'لا توجد عهد مسلّمة',
  'account.emptyDocuments': 'لا توجد مستندات',
  'account.emptyOnboarding': 'لا توجد مهام مفتوحة',
  'account.emptyWarnings': 'لا توجد إنذارات',
  'account.emptyService': 'لا توجد عناصر حاليًا',
  'account.openSection': 'فتح {name}',
  'k.hr-insurance': 'تأميني',
  'd.hr-insurance': 'تغطيتك التأمينية الطبية',
  'k.hr-assets': 'عهدي',
  'd.hr-assets': 'الأصول المسلّمة إليك',
  'k.documents': 'مستنداتي',
  'd.documents': 'مستنداتك الوظيفية',
  'k.hr-onboarding': 'مهام التهيئة',
  'd.hr-onboarding': 'الخطوات المسندة إليك في تهيئتك للعمل',
  'k.hr-warnings': 'إنذاراتي',
  'd.hr-warnings': 'الإنذارات الإدارية المسجلة',
  'k.custom-quiet': 'خدمة أخرى',
  'd.custom-quiet': 'وصف خدمة أخرى',
  'k.hr-pay': 'راتبي وقسائم الرواتب',
  'd.hr-pay': 'قسائم راتبك المعتمدة',
  'k.operations-personal': 'طلباتي',
  'd.operations-personal': 'طلبات خدماتك الوظيفية ومتابعة حالتها.',
}

interface CardFixture {
  id: string
  section: string
  to: string
  data?: { value?: string; caption?: string; rows?: Array<{ id: number; label: string; to: string }> }
  pending?: boolean
  error?: unknown
  action?: { id: string; labelKey: string; icon: string; to: string; capability: string } | null
}

function overviewOptions({
  me = { id: 7, name: 'ريم العنزي', company: { id: 1, name: 'شركة الأفق' } } as { id: number; name: string; platform?: { is_demo: boolean }; company: { id: number; name: string } } | null,
  cards = [] as CardFixture[],
} = {}) {
  const mapped = cards.map(card => ({
    entry: { id: card.id, section: card.section, to: card.to, labelKey: `k.${card.id}`, descriptionKey: `d.${card.id}`, icon: 'i-lucide-circle', capability: 'liwan.internal' },
    data: card.data,
    pending: Boolean(card.pending),
    error: card.error ?? null,
    action: card.action ?? null,
    retry: vi.fn(),
  }))
  return {
    messages,
    stubs: {
      ...DEFAULT_STUBS,
      SharedPageContainer: passthrough('main'),
      SharedPageHeader,
      SharedIdentityCard,
      SharedRecordSection,
      SharedEmptyState,
    },
    globals: {
      useMe: () => ({ me: Vue.ref(me) }),
      useHydrated: () => Vue.ref(true),
    },
    modules: {
      '@/utils/personalEmptyStatus': { personalEmptyStatusKey },
      '@/components/account/PersonalSummaryCard.vue': { __esModule: true, default: PersonalSummaryCard },
      '@/composables/usePersonalOverview': { usePersonalOverview: () => ({ cards: Vue.computed(() => mapped), attention: Vue.computed(() => []) }) },
      '@/composables/usePersonalOrder': {
        usePersonalOrder: (available: () => string[]) => ({
          order: Vue.computed(() => available()),
          move: vi.fn(),
          failed: Vue.ref(false),
        }),
      },
    },
  }
}

function renderOverview(params?: Parameters<typeof overviewOptions>[0]) {
  return renderShared(file, {}, {}, overviewOptions(params))
}

describe('account overview page', () => {
  it('keeps the demo employee profile available without offering identity settings', async () => {
    const html = await renderOverview({ me: { id: 7, name: 'زائر التجربة', company: { id: 1, name: 'شركة تجريبية' }, platform: { is_demo: true } }, cards: [{ id: 'hr-profile', section: 'profile', to: '/account/profile', data: { value: 'زائر التجربة' } }] })
    expect(html).toContain('href="/account/profile"')
    expect(html).not.toContain('href="/account/settings"')
  })

  it('places both employment profile and account settings buttons inside SharedIdentityCard #actions with no standalone footer settings button', async () => {
    const html = await renderOverview({
      cards: [
        { id: 'hr-profile', section: 'profile', to: '/account/profile', data: { value: 'ريم العنزي', caption: 'أخصائية موارد بشرية · الموارد البشرية' } },
        { id: 'hr-onboarding', section: 'profile', to: '/account/onboarding', data: { value: '2' } },
        { id: 'hr-leave', section: 'leave', to: '/account/leave', data: { caption: '18 يومًا' } },
      ],
    })
    expect(html).toContain('data-name="ريم العنزي"')
    expect(html).toContain('data-subtitle="أخصائية موارد بشرية · الموارد البشرية"')
    const actionsBlock = html.match(/data-testid="identity-actions"[^>]*>([\s\S]*?)<\/div>/)?.[1] ?? ''
    expect(actionsBlock).toContain('href="/account/profile"')
    expect(actionsBlock).toContain('href="/account/settings"')
    expect(actionsBlock).toContain('variant="outline"')
    expect(actionsBlock).toContain('icon="i-lucide-user-round"')
    expect(actionsBlock).toContain('icon="i-lucide-settings-2"')
    // Account settings link appears only once (inside the banner, not duplicated at the bottom of the page).
    expect(html.match(/href="\/account\/settings"/g)).toHaveLength(1)
    expect(html).not.toContain('data-card-id="hr-profile"')
    expect(html).toContain('data-card-id="hr-onboarding"')
    expect(html).toContain('data-card-id="hr-leave"')
  })

  it('renders the 4 everyday cards in a compact 4-column desktop grid and compacts empty read-only services in a 3-column desktop grid with explicit per-service empty statuses', async () => {
    const html = await renderOverview({
      cards: [
        { id: 'hr-profile', section: 'profile', to: '/account/profile', data: { value: 'ريم العنزي', caption: 'مديرة عمليات' } },
        { id: 'hr-leave', section: 'leave', to: '/account/leave', data: { caption: '18 يومًا' } },
        { id: 'operations-personal', section: 'requests', to: '/account/requests', data: { value: '0', rows: [] } },
        { id: 'hr-schedule', section: 'schedule', to: '/account/schedule', data: { caption: 'لا توجد تكليفات' } },
        { id: 'hr-pay', section: 'pay', to: '/account/pay', data: { value: '0', rows: [] } },
        { id: 'hr-insurance', section: 'profile', to: '/account/insurance', data: { value: '0', caption: 'تغطيتك التأمينية الطبية', rows: [] } },
        { id: 'hr-assets', section: 'assets', to: '/account/assets', data: { value: '0', caption: 'الأصول المسلّمة إليك', rows: [] } },
        { id: 'documents', section: 'documents', to: '/account/documents', data: { value: '0', rows: [] } },
        { id: 'hr-onboarding', section: 'profile', to: '/account/onboarding', data: { value: '0', caption: 'خطوات مفتوحة', rows: [] } },
        { id: 'hr-warnings', section: 'profile', to: '/account/warnings', data: { value: '0', caption: 'الإنذارات الإدارية المسجلة', rows: [] } },
        { id: 'custom-quiet', section: 'profile', to: '/account/custom', data: { value: '0', rows: [] } },
      ],
    })
    expect(html).toContain('data-testid="personal-primary-grid"')
    expect(html).toContain('grid gap-(--liwan-gap-card) sm:grid-cols-2 xl:grid-cols-4')
    expect(html).toContain('data-card-id="hr-leave"')
    expect(html).toContain('data-card-id="operations-personal"')
    expect(html).toContain('data-card-id="hr-schedule"')
    expect(html).toContain('data-card-id="hr-pay"')
    expect(html).not.toContain('data-card-id="hr-insurance"')
    expect(html).not.toContain('data-card-id="hr-assets"')
    expect(html).not.toContain('data-card-id="documents"')
    expect(html).not.toContain('data-card-id="hr-onboarding"')
    expect(html).not.toContain('data-card-id="hr-warnings"')

    expect(html).toContain('data-testid="personal-other-services"')
    expect(html).toContain('grid gap-3 sm:grid-cols-2 lg:grid-cols-3')
    expect(html).toContain('data-title="خدمات أخرى"')
    expect(html).toContain('data-description="لا توجد عناصر نشطة حاليًا — يمكنك فتح أي خدمة للاطلاع على تفاصيلها."')
    expect(html).toMatch(/data-testid="personal-quiet-hr-insurance"[^>]*>[\s\S]*?لا توجد وثيقة مسجّلة/)
    expect(html).toMatch(/data-testid="personal-quiet-hr-assets"[^>]*>[\s\S]*?لا توجد عهد مسلّمة/)
    expect(html).toMatch(/data-testid="personal-quiet-documents"[^>]*>[\s\S]*?لا توجد مستندات/)
    expect(html).toMatch(/data-testid="personal-quiet-hr-onboarding"[^>]*>[\s\S]*?لا توجد مهام مفتوحة/)
    expect(html).toMatch(/data-testid="personal-quiet-hr-warnings"[^>]*>[\s\S]*?لا توجد إنذارات/)
    expect(html).toMatch(/data-testid="personal-quiet-custom-quiet"[^>]*>[\s\S]*?لا توجد عناصر حاليًا/)
    expect(html).not.toContain('خطوات مفتوحة')
    expect(html).toContain('i-lucide-chevron-left')
    expect(html).toContain('ltr:rotate-180')
  })

  it('falls back to company name when profile value duplicates me.name with no caption or when employee is unlinked', async () => {
    const noCaption = await renderOverview({
      cards: [{ id: 'hr-profile', section: 'profile', to: '/account/profile', data: { value: 'ريم العنزي', caption: '' } }],
    })
    expect(noCaption).toContain('data-subtitle="شركة الأفق"')
    expect(noCaption).not.toContain('data-testid="account-empty"')

    const unlinked = await renderOverview({
      cards: [{ id: 'hr-profile', section: 'profile', to: '/account/profile', data: { caption: 'لم يُربط حسابك بملف موظف بعد.' } }],
    })
    expect(unlinked).toContain('data-subtitle="شركة الأفق"')
  })

  it('shows the empty state when the account has no personal services at all', async () => {
    const html = await renderOverview({ cards: [] })
    expect(html).toContain('data-testid="account-empty"')
  })

  it('renders the header card-order control as a quiet ghost sm button by default and switches to primary soft while customize mode is active', async () => {
    const opts = overviewOptions({
      cards: [
        { id: 'hr-leave', section: 'leave', to: '/account/leave', data: { caption: '18 يومًا' } },
        { id: 'hr-insurance', section: 'profile', to: '/account/insurance', data: { value: '0', rows: [] } },
      ],
    })
    const Page = loadShared(file, opts)
    const app = hostRenderer.createApp(Page)
    for (const [name, stub] of Object.entries(opts.stubs)) app.component(name, stub)
    const host = createHostNode()
    app.mount(host)

    const cardIds = (node: HostNode): string[] => [
      ...(typeof node.props['data-card-id'] === 'string' ? [node.props['data-card-id']] : []),
      ...node.children.flatMap(cardIds),
    ]
    expect(cardIds(host)).toEqual(['hr-leave'])
    expect(findNode(host, node => node.props['data-testid'] === 'personal-other-services')).toBeTruthy()

    const customizeBtn = findNode(host, node => node.props.label === 'ترتيب البطاقات')!
    expect(customizeBtn.props.color).toBe('neutral')
    expect(customizeBtn.props.variant).toBe('ghost')
    expect(customizeBtn.props.size).toBe('sm')
    expect(customizeBtn.props.class).toBe('text-muted hover:text-highlighted')
    expect(customizeBtn.props['aria-pressed']).toBe(false)

    ;(customizeBtn.props.onClick as () => void)()
    await Vue.nextTick()
    expect(cardIds(host)).toEqual(['hr-leave', 'hr-insurance'])
    expect(findNode(host, node => node.props['data-testid'] === 'personal-other-services')).toBeUndefined()

    const doneBtn = findNode(host, node => node.props.label === 'تم الترتيب')!
    expect(doneBtn.props.color).toBe('primary')
    expect(doneBtn.props.variant).toBe('soft')
    expect(doneBtn.props.size).toBe('sm')
    expect(doneBtn.props.class).toBe('')
    expect(doneBtn.props['aria-pressed']).toBe(true)

    ;(doneBtn.props.onClick as () => void)()
    await Vue.nextTick()
    expect(cardIds(host)).toEqual(['hr-leave'])
    expect(findNode(host, node => node.props['data-testid'] === 'personal-other-services')).toBeTruthy()
    const restoredBtn = findNode(host, node => node.props.label === 'ترتيب البطاقات')!
    expect(restoredBtn.props.color).toBe('neutral')
    expect(restoredBtn.props.variant).toBe('ghost')
    expect(restoredBtn.props.class).toBe('text-muted hover:text-highlighted')
  })
})

describe('PersonalSummaryCard zero-value presentation', () => {
  const renderCard = (props: Record<string, unknown>) => renderShared(summaryCardFile, props, {}, {
    messages,
    modules: { '@/utils/personalEmptyStatus': { personalEmptyStatusKey } },
    stubs: {
      ...DEFAULT_STUBS,
      SharedRecordSection,
      SharedPageState: passthrough('div'),
    },
    globals: {
      useHydrated: () => Vue.ref(true),
    },
  })

  it('replaces a giant bold 0 with a quiet status line on zero-count cards while keeping text-xl for non-zero values', async () => {
    const zeroPay = await renderCard({
      entry: { id: 'hr-pay', section: 'pay', labelKey: 'k.hr-pay', descriptionKey: 'd.hr-pay', icon: 'i-lucide-receipt', to: '/account/pay', capability: 'hr.employees.read' },
      data: { value: '0', caption: 'قسائم راتب معتمدة', rows: [] },
    })
    expect(zeroPay).toContain('data-testid="personal-summary-empty"')
    expect(zeroPay).toContain('لا توجد قسائم راتب معتمدة بعد')
    expect(zeroPay).not.toContain('text-xl font-semibold')

    const nonZeroPay = await renderCard({
      entry: { id: 'hr-pay', section: 'pay', labelKey: 'k.hr-pay', descriptionKey: 'd.hr-pay', icon: 'i-lucide-receipt', to: '/account/pay', capability: 'hr.employees.read' },
      data: { value: '4', caption: 'قسائم راتب معتمدة', rows: [] },
    })
    expect(nonZeroPay).toContain('text-xl font-semibold')
    expect(nonZeroPay).toContain('>4</p>')
    expect(nonZeroPay).not.toContain('personal-summary-empty')
  })

  it('stretches SharedRecordSection body to full height and pins the action row to the bottom edge', async () => {
    const html = await renderCard({
      entry: { id: 'hr-pay', section: 'pay', labelKey: 'k.hr-pay', descriptionKey: 'd.hr-pay', icon: 'i-lucide-receipt', to: '/account/pay', capability: 'hr.employees.read' },
      data: { value: '0', rows: [] },
    })
    expect(html).toContain('flex h-full flex-col [&amp;&gt;div]:flex [&amp;&gt;div]:flex-1 [&amp;&gt;div]:flex-col')
    expect(html).toContain('mt-auto flex flex-wrap items-center justify-start gap-2 pt-1')
  })
})
