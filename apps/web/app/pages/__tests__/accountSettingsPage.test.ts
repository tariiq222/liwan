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
  props: { title: String, variant: String },
  setup: (props, { attrs, slots }) => () => Vue.h('section', { ...attrs, 'data-record-title': props.title ?? '', 'data-record-variant': props.variant ?? '' }, slots.default?.()),
})

const messages = {
  'auth.username': 'اسم المستخدم',
  'account.settings': 'إعدادات حسابي',
  'account.settingsDescription': 'حدّث كلمة المرور واختر المظهر واللغة وحجم الخط.',
  'account.identity': 'حسابي',
  'account.mobile': 'رقم الجوال',
  'account.noMobile': 'لم يُضف بعد',
  'account.addMobile': 'إضافة رقم',
  'account.changeMobile': 'تعديل الرقم',
  'account.company': 'المنشأة',
  'account.preferences': 'تفضيلاتي',
  'account.preferencesHint': 'تُحفظ التفضيلات تلقائيًا فور اختيارها.',
  'account.passwordTitle': 'تغيير كلمة المرور',
  'account.fontPreviewGlyph': 'أ',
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

function renderSettings(mobile: string | null = null) {
  return renderShared(file, {}, {}, {
    messages,
    stubs: {
      ...DEFAULT_STUBS,
      SharedSettingsPage: passthrough('main'),
      SharedPageHeader: passthrough('header'),
      SharedRecordSection,
      SharedFormSection,
      SharedSegmentedControl: passthrough('div'),
    },
    globals: {
      useToast: () => ({ add: vi.fn() }),
      useMe: () => ({ me: Vue.ref({ id: 1, login: 'reem@example.com', mobile, company: { id: 1, name: 'شركة الأفق' } }) }),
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
  it('renders a 3-column identity card with an explicit outline mobile action button, matches the 3-column preferences layout, and sizes logout intrinsically', async () => {
    const html = await renderSettings('+966501234567')
    expect(html).toContain('data-testid="account-identity-card"')
    expect(html).toContain('data-record-title="حسابي"')
    expect(html).toContain('data-record-variant="panel"')
    expect(html).toContain('reem@example.com')
    expect(html).toContain('+966501234567')
    expect(html).toContain('شركة الأفق')
    expect(html).toMatch(/<a[^>]*color="neutral"[^>]*variant="outline"[^>]*size="xs"[^>]*label="تعديل الرقم"[^>]*href="\/account\/mobile"/)
    expect(html.match(/md:grid-cols-3/g)?.length).toBeGreaterThanOrEqual(2)
    expect(html).toContain('data-section-title="تفضيلاتي"')
    expect(html).toContain('data-section-description="تُحفظ التفضيلات تلقائيًا فور اختيارها."')
    expect(html).toContain('justify-self-start')
    expect(html).not.toContain('class="self-start"')
  })

  it('shows the add-mobile outline button when no mobile number is set', async () => {
    const html = await renderSettings(null)
    expect(html).toContain('لم يُضف بعد')
    expect(html).toMatch(/<a[^>]*color="neutral"[^>]*variant="outline"[^>]*size="xs"[^>]*label="إضافة رقم"[^>]*href="\/account\/mobile"/)
  })
})
