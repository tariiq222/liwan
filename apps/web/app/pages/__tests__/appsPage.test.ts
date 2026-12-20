import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../apps/index.vue')
const components = resolve(import.meta.dirname, '../../components')
const section = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })
const SharedEmptyState = Vue.defineComponent({ inheritAttrs: false, props: { title: { type: String, default: '' }, description: { type: String, default: '' } }, setup: (props, { attrs, slots }) => () => Vue.h('div', attrs, [props.title, props.description, slots.action?.()]) })
const Row = Vue.defineComponent({
  props: { card: { type: Object, default: () => ({}) }, description: { type: String, default: '' }, pinned: Boolean, pinPending: Boolean },
  emits: ['togglePin'],
  setup: (props, { emit }) => () => Vue.h('article', { 'data-app': (props.card as { id: string }).id, 'data-pinned': String(props.pinned), 'data-disabled': String(props.pinPending), onClick: () => emit('togglePin') }, props.description),
})
const LockedRow = Vue.defineComponent({
  props: { app: { type: Object, default: () => ({}) }, canRequest: Boolean, actionPending: Boolean },
  setup: (props) => () => Vue.h('article', {
    'data-locked': (props.app as { appId: string }).appId,
    'data-can-request': String(props.canRequest),
    'data-pending': String(props.actionPending),
  }),
})
const messages = {
  'nav.apps': 'التطبيقات', 'nav.ai': 'ليوان AI', 'nav.tasks': 'أعمالي', 'nav.crm': 'إدارة العملاء',
  'home.empty': 'لا توجد مساحات عمل', 'launcher.title': 'كل التطبيقات', 'launcher.subtitle': 'ثبّت التطبيقات التي تريدها لتظهر في قائمتك الجانبية.',
  'launcher.included.title': 'الأساسية', 'launcher.included.subtitle': 'مشمولة مع منصة ليوان.', 'launcher.addon.title': 'الإضافية', 'launcher.addon.subtitle': 'تطبيقات متخصصة لشغلك.',
  'launcher.locked.title': 'خارج اشتراكك', 'launcher.locked.subtitle': 'تُرتَّب مع فريق المبيعات.',
  'launcher.apps.tasks.description': 'مهامك الشخصية',
}
const t = (key: string, params: Record<string, unknown> = {}) => (messages[key as keyof typeof messages] ?? key).replace(/\{(\w+)\}/g, (_, name: string) => String(params[name]))
const te = (key: string) => key in messages
const card = (id: string, plan: 'included' | 'addon', pinnable = true) => ({ id, labelKey: `nav.${id}`, icon: 'i-lucide-circle', to: `/${id}`, pinnable, category: 'team', plan, surface: 'lav', figures: [] })
const locked = (appId: string) => ({ appId, labelKey: `nav.${appId}`, icon: 'i-lucide-users' })

function setup({
  cards = [card('ai', 'included', false), card('tasks', 'included'), card('crm', 'addon')],
  pins = ['tasks'],
  hydrated = true,
  lockedApps = [] as Array<ReturnType<typeof locked>>,
  saas = true,
  canManage = false,
} = {}) {
  const toggle = vi.fn()
  const useRailPins = vi.fn(() => ({ pins: Vue.ref(pins), toggle }))
  const usePageHeader = vi.fn()
  const UInput = Vue.defineComponent({ inheritAttrs: false, props: { modelValue: String }, setup: (props, { attrs }) => () => Vue.h('input', { ...attrs, value: props.modelValue }) })
  const SharedKpiToggle = Vue.defineComponent({ inheritAttrs: false, setup: () => () => null })
  const opts = {
    messages,
    stubs: { ...DEFAULT_STUBS, SharedPageContainer: section('main'), SharedEmptyState, SharedKpiToggle,
      SharedPageHeader: loadShared('PageHeader', { messages, globals: { usePageHeader, useFrameOwnsHeading: () => Vue.ref(false), useEscapeBack: vi.fn() } }),
    },
    globals: { useI18n: () => ({ t, te }), useHydrated: () => Vue.ref(hydrated), ref: Vue.ref, computed: Vue.computed, useMe: () => ({ me: Vue.ref({ commercial: { mode: saas ? 'saas' : 'non_saas' } }) }) },
    modules: {
      '@/components/home/HomeSection.vue': { __esModule: true, default: loadShared(resolve(components, 'home/HomeSection.vue'), { messages }) },
      '@/components/launcher/LauncherRow.vue': { __esModule: true, default: Row },
      '@/components/launcher/LauncherLockedRow.vue': { __esModule: true, default: LockedRow },
      '@/composables/useAppCards': { useAppCards: () => ({ cards: Vue.computed(() => cards) }) },
      '@/composables/setup/useSetupWizard': { isSetupSaas: (mode: string | null | undefined) => mode !== 'non_saas' },
      '@/utils/customerCapabilities': { canRequestChange: () => canManage },
      '@/utils/lockedApplication': { lockedApplications: () => lockedApps },
      '@/composables/useRailPins': { useRailPins },
    },
  }
  return { opts, toggle, useRailPins, usePageHeader }
}
const rows = (html: string) => [...html.matchAll(/data-app="([^"]+)"/g)].map(match => match[1])

describe('apps page', () => {
  it('has the directory icon and pin line, and the two groups in order with the assistant first', async () => {
    const { opts } = setup()
    const html = await renderShared(file, {}, {}, opts)
    expect(html).toContain('data-testid="apps-page"')
    expect(html).toContain('i-lucide-layout-grid')
    expect(html).toMatch(/<h1[^>]*>[^]*?كل التطبيقات[^]*?<\/h1>/)
    expect(html).toContain('ثبّت التطبيقات التي تريدها لتظهر في قائمتك الجانبية.')
    expect(html.indexOf('الأساسية')).toBeLessThan(html.indexOf('الإضافية'))
    expect(rows(html)).toEqual(['ai', 'tasks', 'crm'])
    expect(html).toContain('مهامك الشخصية')
    expect(html.indexOf('data-app="tasks"')).toBeLessThan(html.indexOf('الإضافية'))
    expect(html.indexOf('data-app="crm"')).toBeGreaterThan(html.indexOf('الإضافية'))
  })

  it('leaves out a group that has no application, and says so when there is none at all', async () => {
    const onlyAddons = await renderShared(file, {}, {}, setup({ cards: [card('crm', 'addon')] }).opts)
    expect(onlyAddons).not.toContain('apps-included')
    expect(onlyAddons).toContain('apps-addon')
    const none = await renderShared(file, {}, {}, setup({ cards: [] }).opts)
    expect(none).toContain('data-testid="apps-empty"')
    expect(none).not.toContain('apps-included')
  })

  it('pins only the applications the sidebar does not always show, and marks the pinned ones and never disables a pin once hydrated', async () => {
    const { opts, useRailPins } = setup({ pins: ['tasks'] })
    const html = await renderShared(file, {}, {}, opts)
    expect((useRailPins.mock.calls[0] as unknown as [() => string[]])[0]()).toEqual(['tasks', 'crm'])
    expect(html).toMatch(/data-app="tasks" data-pinned="true" data-disabled="false"/)
    expect(html).toMatch(/data-app="crm" data-pinned="false" data-disabled="false"/)
  })

  it('keeps pins disabled until the page is hydrated', async () => {
    const html = await renderShared(file, {}, {}, setup({ hydrated: false }).opts)
    expect(html).toMatch(/data-app="tasks" data-pinned="true" data-disabled="true"/)
  })

  it('registers its title', async () => {
    const { opts, usePageHeader } = setup()
    await renderShared(file, {}, {}, opts)
    expect((usePageHeader.mock.calls[0] as unknown as [() => string])[0]()).toBe('كل التطبيقات')
  })

  it('lists the applications outside the subscription with no price, and hides the section when there are none', async () => {
    const none = await renderShared(file, {}, {}, setup({ lockedApps: [] }).opts)
    expect(none).not.toContain('data-testid="apps-locked"')

    const html = await renderShared(file, {}, {}, setup({ lockedApps: [locked('hr')], canManage: true, hydrated: false }).opts)
    expect(html).toContain('data-testid="apps-locked"')
    expect(html).toContain('خارج اشتراكك')
    expect(html).toContain('data-locked="hr" data-can-request="true" data-pending="true"')
    expect(html).not.toMatch(/ر\.س|SAR|\/ شهر/)
  })

  it('gives a reader who may not manage the subscription the row without a request action', async () => {
    const html = await renderShared(file, {}, {}, setup({ lockedApps: [locked('hr')], canManage: false }).opts)
    expect(html).toContain('data-locked="hr" data-can-request="false"')
  })

  it('offers no locked applications in non_saas', async () => {
    const html = await renderShared(file, {}, {}, setup({ lockedApps: [locked('hr')], saas: false }).opts)
    expect(html).not.toContain('apps-locked')
  })

  it('does not show the empty state when locked applications exist even if active cards are empty', async () => {
    const html = await renderShared(file, {}, {}, setup({ cards: [], lockedApps: [locked('hr')] }).opts)
    expect(html).not.toContain('data-testid="apps-empty"')
    expect(html).toContain('data-testid="apps-locked"')
  })

  it('has no in-page search or filter (search is the command palette) and uses a balanced 3-column desktop grid', async () => {
    const html = await renderShared(file, {}, {}, setup().opts)
    for (const gone of ['apps-toolbar', 'apps-filter', 'apps-search', 'apps-no-matches', 'apps-clear-filter', 'data-shortcut-search']) expect(html).not.toContain(gone)
    expect(html).toContain('grid gap-2 sm:grid-cols-2 sm:gap-(--liwan-gap-card) lg:grid-cols-3')
    expect(html).not.toContain('xl:grid-cols-4')
  })
})
