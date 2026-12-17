import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../account/settings.vue')
const passthrough = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })

const SharedFormSection = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: String, description: String, panel: Boolean },
  setup: (props, { slots }) => () => Vue.h('section', { 'data-section-title': props.title, 'data-section-description': props.description ?? '' }, slots.default?.()),
})

const SharedRecordSection = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: String, description: String, variant: String },
  setup: (props, { attrs, slots }) => () => Vue.h('section', {
    ...attrs,
    'data-record-title': props.title ?? '',
    'data-record-description': props.description ?? '',
    'data-record-variant': props.variant ?? '',
  }, [
    slots.actions ? Vue.h('div', { 'data-testid': 'record-actions' }, slots.actions()) : null,
    slots.default?.(),
  ]),
})

const messages = {
  'auth.username': 'اسم المستخدم',
  'account.settings': 'إعدادات حسابي',
  'account.settingsDescription': 'حدّث كلمة المرور واختر المظهر واللغة وحجم الخط.',
  'account.identity': 'حسابي',
  'account.name': 'الاسم',
  'account.mobile': 'رقم الجوال',
  'account.noMobile': 'لم يُضف بعد',
  'account.addMobile': 'إضافة رقم',
  'account.changeMobile': 'تعديل الرقم',
  'account.company': 'المنشأة',
  'account.preferences': 'تفضيلاتي',
  'account.preferencesHint': 'تُحفظ التفضيلات تلقائيًا فور اختيارها.',
  'account.autoSaved': 'تُحفظ تلقائيًا',
  'account.passwordTitle': 'تغيير كلمة المرور',
  'account.sessionTitle': 'الجلسة الحالية',
  'account.sessionHint': 'أنهِ جلستك الحالية على هذا المتصفح.',
  'nav.language': 'اللغة',
  'nav.logout': 'تسجيل الخروج',
  'settings.appearance.mode': 'وضع العرض',
  'settings.appearance.fontSize': 'حجم الخط',
  'settings.appearance.light': 'فاتح',
  'settings.appearance.dark': 'داكن',
  'settings.appearance.small': 'صغير',
  'settings.appearance.medium': 'متوسط',
  'settings.appearance.large': 'كبير',
}

const UButton = Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) {
    return () => {
      const ui = attrs.ui as { leadingIcon?: string } | undefined
      const merged = { ...attrs, ...(ui?.leadingIcon ? { 'data-leading-icon-ui': ui.leadingIcon } : {}) }
      return attrs.to
        ? Vue.h('a', { ...merged, href: typeof attrs.to === 'string' ? attrs.to : '#' }, slots.default?.())
        : Vue.h('button', merged, slots.default?.())
    }
  },
})

function renderSettings(mobile: string | null = null) {
  return renderShared(file, {}, {}, {
    messages,
    stubs: {
      ...DEFAULT_STUBS,
      UButton,
      SharedSettingsPage: passthrough('main'),
      SharedPageHeader: passthrough('header'),
      SharedRecordSection,
      SharedFormSection,
      SharedSegmentedControl: passthrough('div'),
    },
    globals: {
      useToast: () => ({ add: vi.fn() }),
      useMe: () => ({ me: Vue.ref({ id: 1, name: 'ريم العنزي', login: 'reem@example.com', mobile, company: { id: 1, name: 'شركة الأفق' } }) }),
      useHydrated: () => Vue.ref(true),
      useAppearance: () => ({ mode: Vue.ref('light'), fontSize: Vue.ref('medium'), setMode: vi.fn(), setFontSize: vi.fn() }),
    },
    modules: {
      '@/components/account/PasswordForm.vue': { __esModule: true, default: passthrough('form') },
      '@/components/account/RememberedDevicesSection.vue': { __esModule: true, default: passthrough('section') },
      '@/composables/useLocaleChoice': { useLocaleChoice: () => ({ languages: [{ code: 'ar', name: 'العربية' }, { code: 'en', name: 'English' }], choose: vi.fn() }) },
      '@/composables/useSignOut': { useSignOut: () => vi.fn() },
    },
  })
}

describe('account settings page', () => {
  it('renders a 4-column identity card with name and mobile action, an autosaved preferences card without a stray preview glyph, and a bodyful session card', async () => {
    const html = await renderSettings('+966501234567')
    const identityCard = html.match(/<section[^>]*data-testid="account-identity-card"[^>]*>[\s\S]*?<\/section>/)?.[0] ?? ''
    expect(identityCard).toContain('data-record-title="حسابي"')
    expect(identityCard).toContain('data-record-variant="panel"')
    expect(identityCard).toContain('sm:grid-cols-2 lg:grid-cols-4')
    expect(identityCard).toContain('ريم العنزي')
    expect(identityCard).toContain('reem@example.com')
    expect(identityCard).toContain('+966501234567')
    expect(identityCard).toContain('شركة الأفق')
    expect(identityCard).toMatch(/<a[^>]*color="neutral"[^>]*variant="outline"[^>]*size="sm"[^>]*label="تعديل الرقم"[^>]*href="\/account\/mobile"/)

    const preferencesCard = html.match(/<section[^>]*data-testid="account-preferences-card"[^>]*>[\s\S]*?<\/section>/)?.[0] ?? ''
    expect(preferencesCard).toContain('data-record-variant="panel"')
    expect(preferencesCard).toContain('data-record-title="تفضيلاتي"')
    expect(preferencesCard).toContain('data-record-description="تُحفظ التفضيلات تلقائيًا فور اختيارها."')
    expect(preferencesCard).toContain('md:grid-cols-3')
    expect(preferencesCard).toContain('data-testid="record-actions"')
    expect(preferencesCard).toContain('data-testid="preferences-autosaved"')
    expect(preferencesCard).toContain('label="تُحفظ تلقائيًا"')
    expect(preferencesCard).toContain('icon="i-lucide-check"')
    expect(preferencesCard).not.toContain('>أ<')

    const sessionCard = html.match(/<section[^>]*data-testid="account-session-card"[^>]*>[\s\S]*?<\/section>/)?.[0] ?? ''
    expect(sessionCard).toContain('data-record-variant="panel"')
    expect(sessionCard).toContain('data-record-title="الجلسة الحالية"')
    expect(sessionCard).not.toContain('[&amp;&gt;div]:hidden')
    expect(sessionCard).not.toContain('data-testid="record-actions"')
    expect(sessionCard).toContain('flex flex-wrap items-center justify-between gap-3')
    expect(sessionCard).toContain('أنهِ جلستك الحالية على هذا المتصفح.')
    expect(sessionCard).toMatch(/<button[^>]*color="neutral"[^>]*variant="outline"[^>]*size="sm"[^>]*icon="i-lucide-log-out"[^>]*label="تسجيل الخروج"[^>]*data-leading-icon-ui="rtl:rotate-180"/)
    expect(html).not.toContain('justify-self-start')
  })

  it('shows the add-mobile size-sm outline button when no mobile number is set', async () => {
    const html = await renderSettings(null)
    expect(html).toContain('لم يُضف بعد')
    expect(html).toMatch(/<a[^>]*color="neutral"[^>]*variant="outline"[^>]*size="sm"[^>]*label="إضافة رقم"[^>]*href="\/account\/mobile"/)
  })
})
