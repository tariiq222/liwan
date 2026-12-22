import type { FinanceSettings } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import FinanceCreditLimitCard from '../FinanceCreditLimitCard.vue'

const save = vi.hoisted(() => vi.fn())
vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
vi.mock('@/composables/finance/useFinanceSettings', () => ({
  useSaveFinanceSettings: () => ({ mutateAsync: save, isPending: ref(false) }),
}))

const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const baseSettings: FinanceSettings = {
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: true },
  cheques_postdated: 'off',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  statement_locked_lines: 'refuse_file',
  auto_match_scope: 'certain_only',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  recurring_on_lock: 'refuse_notify',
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

async function renderCard(settings: FinanceSettings = baseSettings, canEdit = true) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('watch', watch)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))

  const app = createSSRApp(FinanceCreditLimitCard, {
    settings,
    currency: 'SAR',
    canEdit,
    reloadSettings: async () => settings,
  })
  app.component('SharedSettingsCard', defineComponent({
    props: ['canEdit', 'dirty', 'conflict', 'message', 'title', 'description', 'reloadFailed'],
    setup: (p, { slots }) => () => h('div', {
      'data-card': p.title,
      'data-can-edit': String(p.canEdit),
      'data-dirty': String(p.dirty),
      'data-conflict': String(p.conflict),
      'data-message': p.message,
      'data-reload-failed': String(p.reloadFailed),
    }, slots.default?.()),
  }))
    .component('UFormField', defineComponent({
      props: ['label', 'description', 'error', 'name'],
      setup: (p, { slots }) => () => h('div', { 'data-field': p.name, 'data-label': p.label, 'data-description': p.description, 'data-error': p.error }, slots.default?.()),
    }))
    .component('SharedOptionCards', defineComponent({
      props: ['modelValue', 'options', 'label', 'disabled'],
      setup: p => () => h('div', { 'data-options': p.label, 'data-model': p.modelValue, 'data-disabled': String(p.disabled) },
        p.options.map((option: { value: string; label: string; description: string }) => h('span', { 'data-option': option.value, 'data-option-label': option.label, 'data-option-hint': option.description }))),
    }))
    .component('SharedMoneyField', defineComponent({
      props: ['modelValue', 'label', 'unit', 'help', 'error', 'disabled', 'submitted', 'name'],
      setup: p => () => h('div', { 'data-money': p.name, 'data-value': p.modelValue, 'data-unit': p.unit, 'data-help': p.help, 'data-error': p.error, 'data-disabled': String(p.disabled) }),
    }))
    .component('UAlert', defineComponent({
      props: ['title', 'description'],
      setup: p => () => h('div', { 'data-alert': p.title }, [p.title, p.description]),
    }))
  return await renderToString(app)
}

describe('FinanceCreditLimitCard', () => {
  it('shows the three modes with their explanations, the company default in company currency, and the scope notes', async () => {
    const html = await renderCard()
    expect(html).toContain('finance.settings.creditLimits.title')
    expect(html).toContain('data-card="finance.settings.creditLimits.title"')
    expect(html).toContain('data-can-edit="true"')
    expect(html).toContain('data-dirty="false"')
    expect(html).toContain('data-model="warn"')
    for (const mode of ['off', 'warn', 'block']) {
      expect(html).toContain(`data-option="${mode}"`)
      expect(html).toContain(`finance.settings.creditLimits.mode.options.${mode}`)
      expect(html).toContain(`finance.settings.creditLimits.mode.options.${mode}Hint`)
    }
    expect(html).toContain('data-money="account_default_credit_limit"')
    expect(html).toContain('data-value="7500"')
    expect(html).toContain('data-unit="SAR"')
    expect(html).toContain('finance.settings.creditLimits.scopeNote')
    expect(html).toContain('finance.settings.creditLimits.documentsNote')
    // Editing follows `can_manage`, never the inherited-approval-policy flags.
    expect(html).toContain('data-disabled="false"')
    expect(html).not.toContain('data-alert="finance.settings.creditLimits.readOnly"')
  })

  it('offers counting or ignoring uncollected cheques with their explanations at the saved value', async () => {
    const html = await renderCard({ ...baseSettings, credit_open_cheques: 'ignore' })
    expect(html).toContain('finance.settings.creditLimits.openCheques.label')
    for (const value of ['count', 'ignore']) {
      expect(html).toContain(`data-option="${value}"`)
      expect(html).toContain(`finance.settings.creditLimits.openCheques.options.${value}`)
      expect(html).toContain(`finance.settings.creditLimits.openCheques.options.${value}Hint`)
    }
    expect(html).toContain('data-model="ignore"')
  })

  it('renders read-only controls and the read-only notice when the caller cannot manage', async () => {
    const html = await renderCard({ ...baseSettings, can_manage: false }, false)
    expect(html).toContain('data-can-edit="false"')
    expect(html).toContain('data-alert="finance.settings.creditLimits.readOnly"')
    expect(html).toContain('data-disabled="true"')
  })
})
