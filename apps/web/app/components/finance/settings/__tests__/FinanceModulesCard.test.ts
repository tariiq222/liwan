import type { FinanceSettings } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import FinanceModulesCard from '../FinanceModulesCard.vue'

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
const save = vi.hoisted(() => vi.fn())
vi.mock('@/composables/finance/useFinanceSettings', () => ({
  useSaveFinanceSettings: () => ({ mutateAsync: save }),
}))

const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const baseSettings: FinanceSettings = {
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: true, cheques: false, approvals: true },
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
  credit_limit_mode: 'off', credit_open_cheques: 'count', vendor_withholding: 'suggest',
  account_default_credit_limit: 0,
  payment_posting_mode: 'immediate',
  approved_invoice_max_age_days: null,
  policy: {
    customer_invoice: { ...defaultRow, invoice_date_on_post: 'keep' },
    vendor_bill: { ...defaultRow },
    payment: { ...defaultRow },
    entry: { ...defaultRow },
  },
  branch_policy: 'own',
  policy_source: { id: 1, name: 'شركة المثال' },
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 5,
  own_policy: null,
  pending_approval_count: 0,
  can_manage: true,
  revision: 5,
}

afterEach(() => {
  save.mockReset()
  vi.unstubAllGlobals()
})

async function renderModules(settings: FinanceSettings) {
  const switches = new Map<string, (value: boolean) => Promise<void>>()
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))

  const app = createSSRApp(FinanceModulesCard, {
    settings,
    canEdit: true,
    reloadSettings: async () => settings,
  })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedSettingsList', pass)
    .component('SharedSettingRow', pass)
    .component('UFormField', pass)
    .component('SharedInlineConfirm', pass)
    .component('USwitch', defineComponent({
      props: ['modelValue', 'disabled'],
      setup: (p, { attrs }) => {
        const testId = String(attrs['data-testid'] ?? '')
        switches.set(testId, attrs['onUpdate:modelValue'] as (value: boolean) => Promise<void>)
        return () => h('input', { type: 'checkbox', checked: p.modelValue, disabled: p.disabled })
      },
    }))
  const html = await renderToString(app)
  return { html, switches }
}

describe('FinanceModulesCard', () => {
  it('saves immediately when turning off recurring with zero scheduled documents', async () => {
    save.mockResolvedValue({ ...baseSettings, modules: { ...baseSettings.modules, recurring: false }, revision: 6 })
    const { switches } = await renderModules(baseSettings)
    await switches.get('finance-module-switch-recurring')!(false)
    expect(save).toHaveBeenCalledExactlyOnceWith({ modules: { recurring: false }, revision: 5 })
  })

  it('defers turning off recurring behind inline confirmation while scheduled documents exist', async () => {
    const { switches } = await renderModules({ ...baseSettings, scheduled_document_count: 3 })
    await switches.get('finance-module-switch-recurring')!(false)
    expect(save).not.toHaveBeenCalled()
  })
})
