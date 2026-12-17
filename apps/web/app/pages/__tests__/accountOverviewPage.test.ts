import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../account/index.vue')
const passthrough = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })

const SharedIdentityCard = Vue.defineComponent({
  inheritAttrs: false,
  props: { id: Number, name: String, subtitle: String },
  setup: (props, { slots }) => () => Vue.h('section', { 'data-testid': 'identity-card', 'data-name': props.name, 'data-subtitle': props.subtitle ?? '' }, [
    Vue.h('p', props.name),
    Vue.h('p', props.subtitle ?? ''),
    slots.badge?.(),
  ]),
})

const PersonalSummaryCard = Vue.defineComponent({
  inheritAttrs: false,
  props: { entry: { type: Object, required: true } },
  setup: props => () => Vue.h('article', { 'data-card-id': (props.entry as { id: string }).id }),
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
  'account.settings': 'إعدادات حسابي',
  'account.noServices': 'لا توجد خدمات شخصية متاحة لحسابك حاليًا',
  'account.noServicesHint': 'يمكنك إدارة إعدادات حسابك.',
}

interface CardFixture {
  id: string
  section: string
  to: string
  data?: { value?: string; caption?: string }
}

function renderOverview({
  me = { id: 7, name: 'ريم العنزي', company: { id: 1, name: 'شركة الأفق' } } as { id: number; name: string; company: { id: number; name: string } } | null,
  cards = [] as CardFixture[],
} = {}) {
  const mapped = cards.map(card => ({
    entry: { id: card.id, section: card.section, to: card.to, labelKey: `k.${card.id}`, descriptionKey: `d.${card.id}`, icon: 'i-lucide-circle', capability: 'liwan.internal' },
    data: card.data,
    pending: false,
    error: null,
    action: null,
    retry: vi.fn(),
  }))
  return renderShared(file, {}, {}, {
    messages,
    stubs: {
      ...DEFAULT_STUBS,
      SharedPageContainer: passthrough('main'),
      SharedPageHeader,
      SharedIdentityCard,
      SharedRecordSection: passthrough('section'),
      SharedEmptyState,
    },
    globals: {
      useMe: () => ({ me: Vue.ref(me) }),
      useHydrated: () => Vue.ref(true),
    },
    modules: {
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
  })
}

describe('account overview page', () => {
  it('avoids repeating the user name in SharedIdentityCard, uses a secondary profile button, excludes only the profile summary card, and sizes settings button intrinsically', async () => {
    const html = await renderOverview({
      cards: [
        { id: 'hr-profile', section: 'profile', to: '/account/profile', data: { value: 'ريم العنزي', caption: 'أخصائية موارد بشرية · الموارد البشرية' } },
        { id: 'hr-onboarding', section: 'profile', to: '/account/onboarding', data: { value: '2' } },
        { id: 'hr-leave', section: 'leave', to: '/account/leave', data: { caption: '18 يومًا' } },
      ],
    })
    expect(html).toContain('data-name="ريم العنزي"')
    expect(html).toContain('data-subtitle="أخصائية موارد بشرية · الموارد البشرية"')
    expect(html).toContain('href="/account/profile"')
    expect(html).toContain('variant="outline"')
    expect(html).toContain('icon="i-lucide-user-round"')
    expect(html).not.toContain('data-card-id="hr-profile"')
    expect(html).toContain('data-card-id="hr-onboarding"')
    expect(html).toContain('data-card-id="hr-leave"')
    expect(html).toContain('justify-self-start')
    expect(html).not.toContain('class="self-start"')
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
})
