import type { FinanceSettings, FinanceSettingsPreset } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import FinancePresetsCard from '../FinancePresetsCard.vue'

const save = vi.hoisted(() => vi.fn())
const createDefault = vi.hoisted(() => vi.fn())

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
vi.mock('@/composables/finance/useFinanceApprovals', () => ({
  useCreateDefaultFinanceApprovalProcess: () => ({ mutateAsync: createDefault, isPending: ref(false) }),
}))
vi.mock('@/composables/finance/useFinanceSettings', async () => {
  const actual = await vi.importActual<typeof import('../../../../composables/finance/useFinanceSettings')>('../../../../composables/finance/useFinanceSettings')
  return {
    ...actual,
    useSaveFinanceSettings: () => ({ mutateAsync: save, isPending: ref(false) }),
  }
})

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
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 2,
  own_policy: null,
  pending_approval_count: 0,
  credit_limit_mode: 'block',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 0,
  can_manage: true,
  revision: 2,
}

const presets: FinanceSettingsPreset[] = [
  { key: 'trading', values: { modules: { cheques: true, multi_currency: true }, cheques_postdated: 'on', policy: { vendor_bill: { segregation: 'creator_cannot_post' } } }, matches: false },
]

afterEach(() => {
  save.mockReset()
  createDefault.mockReset()
  vi.unstubAllGlobals()
})

async function renderCard(settings: FinanceSettings = baseSettings) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('watch', watch)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))

  const app = createSSRApp(FinancePresetsCard, {
    settings,
    presets,
    canEdit: true,
    reloadSettings: async () => settings,
    reloadPresets: async () => presets,
  })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedSettingsCard', pass)
    .component('SharedOptionCards', pass)
    .component('SharedInlineConfirm', pass)
    .component('SharedSubCard', pass)
    .component('UAlert', defineComponent({ props: ['title'], setup: p => () => h('div', p.title) }))
    .component('UIcon', pass)
    .component('UButton', defineComponent({ props: ['label', 'to'], setup: p => () => h('button', { 'data-to': p.to }, p.label) }))
  return await renderToString(app)
}

describe('FinancePresetsCard', () => {
  it('offers creating the default vendor bill approval process when approvals module is on', async () => {
    const html = await renderCard(baseSettings)
    expect(html).toContain('finance.sections.presets.approvalsHintOn')
    expect(html).toContain('finance.sections.presets.createDefaultProcess')
    expect(html).toContain('data-to="/settings/apps/finance?tab=compliance#approvals"')
  })

  it('guides the manager to enable approvals first when approvals module is off', async () => {
    const html = await renderCard({
      ...baseSettings,
      modules: { ...baseSettings.modules, approvals: false },
    })
    expect(html).toContain('finance.sections.presets.approvalsHintOff')
    expect(html).not.toContain('finance.sections.presets.createDefaultProcess')
  })
})
