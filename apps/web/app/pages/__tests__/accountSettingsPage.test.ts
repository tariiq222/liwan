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

const messages = {
  'account.settings': 'إعدادات حسابي',
  'account.settingsDescription': 'حدّث كلمة المرور واختر المظهر واللغة وحجم الخط.',
  'account.identity': 'حسابي',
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

describe('account settings page', () => {
  it('shows auto-save hint and 3-column preference layout, and sizes logout button intrinsically', async () => {
    const html = await renderShared(file, {}, {}, {
      messages,
      stubs: {
        ...DEFAULT_STUBS,
        SharedSettingsPage: passthrough('main'),
        SharedPageHeader: passthrough('header'),
        SharedPropertiesPanel: passthrough('section'),
        SharedPropertyRow: passthrough('div'),
        SharedFormSection,
        SharedSegmentedControl: passthrough('div'),
      },
      globals: {
        useToast: () => ({ add: vi.fn() }),
        useMe: () => ({ me: Vue.ref({ id: 1, login: 'reem@example.com', mobile: null, company: { id: 1, name: 'شركة الأفق' } }) }),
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
    expect(html).toContain('data-section-title="تفضيلاتي"')
    expect(html).toContain('data-section-description="تُحفظ التفضيلات تلقائيًا فور اختيارها."')
    expect(html).toContain('md:grid-cols-3')
    expect(html).toContain('justify-self-start')
    expect(html).not.toContain('class="self-start"')
  })
})
