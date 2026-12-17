import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import type { CompanyProfile } from '@liwan/contracts'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as setupSteps from '../../../composables/setup/setupSteps'

const file = resolve(import.meta.dirname, '../CompanyHeaderCard.vue')
const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: String, default: '' }, label: { type: String, default: '' } },
  setup: (props, { attrs }) => () => Vue.h('a', { ...attrs, href: props.to }, props.label),
})
const UAvatar = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('span', attrs) })
const UProgress = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('div', attrs) })
const SharedRecordSection = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('section', attrs, slots.default?.()) })

const fullProfile = (patch: Partial<CompanyProfile> = {}): CompanyProfile => ({
  id: 1,
  name: 'ليوان',
  logo_url: null,
  report_header: null,
  company_registry: '1010',
  vat_registered: true,
  vat_registration_editable: true,
  is_root_company: true,
  vat: '300000000000003',
  address: { street: null, street2: null, city: null, zip: null, state: null, country: null },
  email: null,
  phone: null,
  website: null,
  currency: null,
  completeness: { done: 1, total: 2 },
  extensions: [],
  ...patch,
})

const messages = {
  'setup.reopenEntry': 'معالج الإعداد الأولي',
  'settings.company.completeness': 'أُكمل {done} من {total} من بيانات الشركة',
  'settings.company.missingFields': 'المتبقي لإكمال الملف:',
  'settings.company.name': 'اسم الشركة',
  'settings.company.logo': 'الشعار',
  'settings.company.country': 'الدولة',
  'settings.company.registry': 'رقم السجل التجاري',
  'settings.company.vat': 'الرقم الضريبي',
  'settings.company.street': 'الشارع',
  'settings.company.city': 'المدينة',
  'settings.company.zip': 'الرمز البريدي',
  'settings.company.email': 'البريد الإلكتروني',
  'settings.company.phone': 'رقم الهاتف',
}

async function render(profile: Partial<CompanyProfile> = {}, me: Record<string, unknown> = { capabilities: ['settings.company.manage'], is_root_company: true }) {
  return renderShared(file, { profile: fullProfile(profile) }, {}, {
    messages,
    stubs: { ...DEFAULT_STUBS, UButton, UAvatar, UProgress, SharedRecordSection },
    globals: { useMe: () => ({ me: Vue.ref(me) }) },
    modules: {
      '@liwan/ui/app/utils/avatarTone': { avatarProps: () => ({}) },
      '@/composables/setup/setupSteps': setupSteps,
    },
  })
}

describe('CompanyHeaderCard', () => {
  it('shows the VAT number beside the registry while the company is registered for VAT', async () => {
    expect(await render()).toContain('1010 · 300000000000003')
  })

  it('shows no VAT number for a company that is not registered, even if one is stored', async () => {
    const html = await render({ vat_registered: false })
    expect(html).toContain('1010')
    expect(html).not.toContain('300000000000003')
  })

  it('offers a direct reopen link to /setup for root-company administrators', async () => {
    const html = await render({}, { capabilities: ['settings.company.manage'], is_root_company: true })
    expect(html).toContain('data-testid="company-open-setup"')
    expect(html).toContain('معالج الإعداد الأولي')
    expect(html).toMatch(/href="\/setup"/)
  })

  it('hides the setup link in a branch session or without settings.company.manage', async () => {
    expect(await render({}, { capabilities: ['settings.company.manage'], is_root_company: false })).not.toContain('company-open-setup')
    expect(await render({}, { capabilities: ['settings.company.read'], is_root_company: true })).not.toContain('company-open-setup')
  })

  it('lists clickable jump pills for every missing completeness field, including VAT only when registered', async () => {
    const unregistered = await render({ vat_registered: false, vat: null })
    expect(unregistered).toContain('data-testid="company-completeness-missing"')
    expect(unregistered).toContain('href="#profile"')
    expect(unregistered).toContain('href="#company-street"')
    expect(unregistered).toContain('href="#company-email"')
    expect(unregistered).not.toContain('href="#company-vat"')

    const registeredMissingVat = await render({ vat_registered: true, vat: null })
    expect(registeredMissingVat).toContain('href="#company-vat"')
    expect(registeredMissingVat).toContain('الرقم الضريبي')
  })

  it('hides the missing fields row when all completeness items are filled', async () => {
    const complete = await render({
      logo_url: '/logo.png',
      address: { street: 'King Fahd', street2: null, city: 'Riyadh', zip: '11564', state: null, country: { id: 1, name: 'SA', code: 'SA' } },
      email: 'info@liwan.sa',
      phone: '+966500000000',
      completeness: { done: 10, total: 10 },
    })
    expect(complete).not.toContain('company-completeness-missing')
  })
})
