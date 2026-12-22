import type { FinanceSettings } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import FinanceVendorWithholdingCard from '../FinanceVendorWithholdingCard.vue'

const save = vi.hoisted(() => vi.fn())
vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
vi.mock('@/composables/finance/useFinanceSettings', () => ({
  useSaveFinanceSettings: () => ({ mutateAsync: save, isPending: ref(false) }),
}))

const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const baseSettings: FinanceSettings = {
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: true },
  statement_locked_lines: 'refuse_file',
  auto_match_scope: 'certain_only',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  recurring_on_lock: 'refuse_notify',
  cheques_postdated: 'off',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  scheduled_document_count: 0,
  fx_revaluation_method: 'open_items',
  fx_reversal: 'next_day',
  payment_posting_mode: 'immediate',
  approved_invoice_max_age_days: null,
  policy: {
    customer_invoice: { ...defaultRow, invoice_date_on_post: 'keep' },
    vendor_bill: { ...defaultRow },
    payment: { ...defaultRow },
    entry: { ...defaultRow },
  },
  branch_policy: 'own',
  policy_source: { id: 1, name: 'الشركة الرئيسية' },
  policy_inherited: true,
  policy_read_only: true,
  effective_source_revision: 2,
  own_policy: null,
  pending_approval_count: 0,
  credit_limit_mode: 'warn',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 7500,
  can_manage: true,
  revision: 2,
}

afterEach(() => {
  save.mockReset()
  vi.unstubAllGlobals()
})

async function renderCard(settings: FinanceSettings = baseSettings, canEdit = true, canReadTaxes = true) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('watch', watch)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))

  const app = createSSRApp(FinanceVendorWithholdingCard, { settings, canEdit, canReadTaxes, reloadSettings: async () => settings })
  app.component('SharedSettingsCard', defineComponent({
    props: ['canEdit', 'dirty', 'conflict', 'message', 'title', 'description', 'reloadFailed'],
    setup: (p, { slots }) => () => h('div', { 'data-card': p.title, 'data-can-edit': String(p.canEdit), 'data-dirty': String(p.dirty) }, slots.default?.()),
  }))
    .component('UFormField', defineComponent({
      props: ['label', 'description', 'error', 'name'],
      setup: (p, { slots }) => () => h('div', { 'data-field': p.name, 'data-error': p.error }, slots.default?.()),
    }))
    .component('SharedOptionCards', defineComponent({
      props: ['modelValue', 'options', 'label', 'disabled'],
      setup: p => () => h('div', { 'data-model': p.modelValue, 'data-disabled': String(p.disabled) },
        p.options.map((option: { value: string; label: string; description: string }) => h('span', { 'data-option': option.value, 'data-option-label': option.label, 'data-option-hint': option.description }))),
    }))
    .component('UAlert', defineComponent({
      props: ['title', 'description'],
      setup: (p, { slots }) => () => h('div', { 'data-alert': p.title }, [p.title, p.description, slots.actions?.()]),
    }))
    .component('UButton', defineComponent({
      props: ['to', 'label'],
      setup: p => () => h('a', { 'data-link': JSON.stringify(p.to), 'data-link-label': p.label }),
    }))
  return await renderToString(app)
}

describe('FinanceVendorWithholdingCard', () => {
  it('shows off, suggest and enforce with the effect of each, the scope and the effect on unpaid bills', async () => {
    const html = await renderCard()
    expect(html).toContain('data-card="finance.settings.vendorWithholding.title"')
    expect(html).toContain('data-model="suggest"')
    for (const mode of ['off', 'suggest', 'enforce']) {
      expect(html).toContain(`data-option="${mode}"`)
      expect(html).toContain(`finance.settings.vendorWithholding.mode.options.${mode}Hint`)
    }
    expect(html).toContain('finance.settings.vendorWithholding.effect')
    expect(html).toContain('finance.settings.vendorWithholding.scopeNote')
    expect(html).toContain('data-disabled="false"')
    expect(html).not.toContain('data-alert="finance.settings.vendorWithholding.readOnly"')
  })

  it('links to the archived purchase taxes for a caller who can read taxes, and only then', async () => {
    const withLink = await renderCard()
    expect(withLink).toContain('data-link-label="finance.settings.vendorWithholding.taxesLink"')
    expect(withLink).toContain('&quot;kind&quot;:&quot;purchase&quot;')
    expect(withLink).toContain('&quot;archived&quot;:&quot;true&quot;')
    expect(await renderCard(baseSettings, true, false)).not.toContain('data-link-label')
  })

  it('renders read-only controls and the notice when the caller cannot manage', async () => {
    const html = await renderCard({ ...baseSettings, can_manage: false, vendor_withholding: 'enforce' }, false)
    expect(html).toContain('data-can-edit="false"')
    expect(html).toContain('data-alert="finance.settings.vendorWithholding.readOnly"')
    expect(html).toContain('data-model="enforce"')
    expect(html).toContain('data-disabled="true"')
  })
})
