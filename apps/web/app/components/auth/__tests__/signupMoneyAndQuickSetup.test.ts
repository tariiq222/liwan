import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '../../../../../../packages/ui/test/helpers/renderShared'
import * as quickSetupModule from '../quickSetup'
import { displayNameFromEmail, mergeQuickSetupDraft, normalizeQuickSetupDraft, parseQuickSetupEmails } from '../quickSetup'

const iconStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { name: String },
  setup(props, { attrs }) {
    return () => Vue.h('i', { ...attrs, 'data-icon': props.name })
  },
})

const subCardStub = Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) {
    return () => Vue.h('div', attrs, slots.default?.())
  },
})

const formFieldStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { label: String },
  setup(props, { slots }) {
    return () => Vue.h('label', [props.label, slots.default?.()])
  },
})

const inputStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { disabled: Boolean, type: String, modelValue: String },
  setup(props, { attrs }) {
    return () => Vue.h('input', { ...attrs, type: props.type ?? 'text', value: props.modelValue, disabled: props.disabled })
  },
})

const textareaStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { disabled: Boolean, modelValue: String },
  setup(props, { attrs }) {
    return () => Vue.h('textarea', { ...attrs, value: props.modelValue, disabled: props.disabled })
  },
})

describe('AuthSignupMoney', () => {
  const file = resolve(import.meta.dirname, '../SignupMoney.vue')

  it('renders SAMA i-liwan-riyal left of Western 0-9 digits for SAR in Arabic and English', async () => {
    const arHtml = await renderShared(file, { minor: 9900, currency: 'SAR', exponent: 2 }, {}, {
      globals: { useI18n: () => ({ locale: Vue.ref('ar') }) },
      stubs: { ...DEFAULT_STUBS, UIcon: iconStub },
    })
    expect(arHtml).toContain('dir="ltr"')
    expect(arHtml).toContain('data-icon="i-liwan-riyal"')
    expect(arHtml).toContain('99.00')
    expect(arHtml).toContain('<span class="sr-only">SAR</span>')
    expect(arHtml.indexOf('i-liwan-riyal')).toBeLessThan(arHtml.indexOf('99.00'))

    const enHtml = await renderShared(file, { minor: 125000, currency: 'SAR', exponent: 2 }, {}, {
      globals: { useI18n: () => ({ locale: Vue.ref('en') }) },
      stubs: { ...DEFAULT_STUBS, UIcon: iconStub },
    })
    expect(enHtml).toContain('data-icon="i-liwan-riyal"')
    expect(enHtml).toContain('1,250.00')
    expect(enHtml).toContain('SAR')
  })

  it('falls back to Intl currency formatting for non-SAR currencies without i-liwan-riyal', async () => {
    const html = await renderShared(file, { minor: 4950, currency: 'USD', exponent: 2 }, {}, {
      globals: { useI18n: () => ({ locale: Vue.ref('en') }) },
      stubs: { ...DEFAULT_STUBS, UIcon: iconStub },
    })
    expect(html).not.toContain('i-liwan-riyal')
    expect(html).toContain('49.50')
    expect(html).toContain('$')
  })
})

describe('quickSetup helpers', () => {
  it('parses comma, Arabic-comma, semicolon and newline separated emails, deduplicates and caps at 5', () => {
    const raw = 'Sara@Acme.SA, invalid-email\nali@acme.sa؛ Noura@acme.sa، sara@acme.sa, u4@acme.sa, u5@acme.sa, u6@acme.sa'
    expect(parseQuickSetupEmails(raw)).toEqual([
      'sara@acme.sa',
      'ali@acme.sa',
      'noura@acme.sa',
      'u4@acme.sa',
      'u5@acme.sa',
    ])
  })

  it('normalizes drafts by dropping blank fields and merging server + local drafts cleanly', () => {
    expect(normalizeQuickSetupDraft({ company_registry: '  ', vat: ' 300123456789003 ', city: 'الرياض' })).toEqual({
      vat: '300123456789003',
      city: 'الرياض',
    })
    expect(mergeQuickSetupDraft(
      { company_registry: '1010123456', city: 'جدة', team_emails: ['a@co.sa'] },
      { city: 'الرياض', website: 'https://co.example', team_emails: ['b@co.sa', 'a@co.sa'] },
    )).toEqual({
      company_registry: '1010123456',
      city: 'الرياض',
      website: 'https://co.example',
      team_emails: ['a@co.sa', 'b@co.sa'],
    })
  })

  it('derives clean display names from email addresses', () => {
    expect(displayNameFromEmail('sara.ahmed@acme.sa')).toBe('Sara Ahmed')
    expect(displayNameFromEmail('finance_lead+1@acme.sa')).toBe('Finance Lead 1')
  })
})

describe('AuthSignupQuickSetupCard', () => {
  const file = resolve(import.meta.dirname, '../SignupQuickSetupCard.vue')
  const messages = {
    'signup.quickSetup.title': 'إعداد سريع',
    'signup.quickSetup.subtitle': 'اختياري',
    'signup.quickSetup.saving': 'جارٍ الحفظ…',
    'signup.quickSetup.saved': 'تم الحفظ',
    'signup.quickSetup.companyRegistry': 'السجل التجاري',
    'signup.quickSetup.companyRegistryPlaceholder': '1010XXXXXX',
    'signup.quickSetup.vat': 'الرقم الضريبي',
    'signup.quickSetup.vatPlaceholder': '3XXXXXXXXXXXXXX',
    'signup.quickSetup.city': 'المدينة',
    'signup.quickSetup.cityPlaceholder': 'الرياض',
    'signup.quickSetup.website': 'الموقع الإلكتروني',
    'signup.quickSetup.websitePlaceholder': 'https://company.example',
    'signup.quickSetup.teamEmails': 'دعوة فريقك',
    'signup.quickSetup.teamEmailsPlaceholder': 'a@company.sa',
    'signup.quickSetup.teamEmailsHelp': 'حتى 5 عناوين',
  }

  it('disables inputs before hydration and enables them after hydration', async () => {
    const stubs = { ...DEFAULT_STUBS, SharedSubCard: subCardStub, UFormField: formFieldStub, UInput: inputStub, UTextarea: textareaStub, UIcon: iconStub }
    const modules = { './quickSetup': quickSetupModule }
    const before = await renderShared(file, { modelValue: {} }, {}, { hydrated: false, messages, stubs, modules })
    const beforeInputs = [...before.matchAll(/<(?:input|textarea)\b[^>]*>/g)].map(m => m[0])
    expect(beforeInputs.length).toBe(5)
    for (const tag of beforeInputs) expect(tag).toMatch(/\bdisabled\b/)

    const after = await renderShared(file, { modelValue: { city: 'الرياض' }, saved: true }, {}, { hydrated: true, messages, stubs, modules })
    const afterInputs = [...after.matchAll(/<(?:input|textarea)\b[^>]*>/g)].map(m => m[0])
    expect(afterInputs.length).toBe(5)
    for (const tag of afterInputs) expect(tag).not.toMatch(/\bdisabled\b/)
    expect(after).toContain('تم الحفظ')
  })
})

describe('AuthSignupTrialSummary', () => {
  const file = resolve(import.meta.dirname, '../SignupTrialSummary.vue')
  const moneyStub = Vue.defineComponent({
    props: { minor: Number, currency: String },
    setup(props) {
      return () => Vue.h('span', { 'data-money': `${props.currency ?? 'SAR'}:${props.minor}` })
    },
  })

  it('renders workspace block, today price, estimated post-trial price, included items, and selected apps', async () => {
    const html = await renderShared(file, {
      title: 'ما تحصل عليه',
      todayLabel: 'اليوم',
      todayMinor: 0,
      period: 'لمدة 14 يومًا',
      currency: 'SAR',
      exponent: 2,
      estimatedTitle: 'السعر المقدّر بعد التجربة',
      estimatedMinor: 34900,
      estimatedPeriod: 'شهريًا',
      vatNote: 'شامل ضريبة 15%',
      workspaceHost: 'almadar.liwan.sa',
      companyName: 'شركة المدار',
      email: 'owner@almadar.sa',
      selectedAppsLabel: 'التطبيقات المختارة',
      selectedAppNames: ['إدارة العملاء', 'رسائل العملاء'],
      items: [{ icon: 'i-lucide-users', label: '3 مستخدمين' }],
    }, {}, {
      stubs: { ...DEFAULT_STUBS, UIcon: iconStub, AuthSignupMoney: moneyStub },
    })
    expect(html).toContain('data-testid="signup-summary-workspace"')
    expect(html).toContain('almadar.liwan.sa')
    expect(html).toContain('شركة المدار')
    expect(html).toContain('owner@almadar.sa')
    expect(html).toContain('data-money="SAR:0"')
    expect(html).toContain('data-money="SAR:34900"')
    expect(html).toContain('شامل ضريبة 15%')
    expect(html).toContain('إدارة العملاء · رسائل العملاء')
  })
})
