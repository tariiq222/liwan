import { createI18n } from 'vue-i18n'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, nextTick, reactive, ref, toRaw } from 'vue'
import { renderToString } from 'vue/server-renderer'
import ar from '../../../../../i18n/locales/ar/finance.json'
import en from '../../../../../i18n/locales/en/finance.json'
import FinanceEntryTemplateForm from '../FinanceEntryTemplateForm.vue'
import type { TemplateLineDraft } from '../templateModel'

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/composables/finance/useFinanceEntries', () => ({
  useFinanceGeneralJournals: () => ({ data: ref({ items: [{ id: 2, name: 'Miscellaneous' }] }), isPending: ref(false), error: ref(null) }),
}))
vi.mock('@/composables/finance/useFinanceRecurring', () => ({
  useCreateFinanceEntryTemplate: () => ({ mutateAsync: vi.fn(), isPending: ref(false) }),
  usePatchFinanceEntryTemplate: () => ({ mutateAsync: vi.fn(), isPending: ref(false) }),
}))
vi.mock('../../AccountPicker.vue', () => ({ default: { render: () => null } }))
vi.mock('../../invoices/PartnerPicker.vue', () => ({ default: { render: () => null } }))

afterEach(() => vi.unstubAllGlobals())

async function renderTemplateForm(locale: 'ar' | 'en') {
  const i18n = createI18n({ legacy: false, locale, messages: { ar, en } }) as unknown as {
    global: { t: (key: string, params?: Record<string, unknown>) => string }
  }
  for (const [key, value] of Object.entries({ computed, nextTick, reactive, ref, toRaw })) vi.stubGlobal(key, value)
  vi.stubGlobal('useI18n', () => ({ t: i18n.global.t }))
  vi.stubGlobal('useAccess', () => ({ can: () => true }))
  vi.stubGlobal('useHydrated', () => ref(true))

  const app = createSSRApp(FinanceEntryTemplateForm, {
    backTo: '/finance/accounting/templates',
  })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  for (const name of ['UForm', 'UFormField', 'SharedUnsavedChanges', 'SharedFormSection', 'SharedFormActions']) app.component(name, pass)
  for (const name of ['UAlert', 'UButton', 'UInput', 'USelect', 'SharedErrorSummary']) app.component(name, { render: () => null })
  app.component('SharedLinesEditor', defineComponent({
    props: {
      modelValue: { type: Array, required: true },
      heading: { type: Function, required: true },
    },
    setup: props => () => h('div', (props.modelValue as TemplateLineDraft[]).map((line, index) =>
      h('h3', { 'data-line-index': index }, String(props.heading(line, index))),
    )),
  }))
  return await renderToString(app)
}

describe('FinanceEntryTemplateForm', () => {
  it.each([
    ['ar', 'بند L1', 'بند L2'],
    ['en', 'Line L1', 'Line L2'],
  ] as const)('interpolates line sequence heading in %s without literal {seq}', async (locale, first, second) => {
    const html = await renderTemplateForm(locale)
    expect(html).toContain(first)
    expect(html).toContain(second)
    expect(html).not.toContain('{seq}')
  })
})
