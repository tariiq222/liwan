import type { FinanceSettings } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { ApiError } from '@/composables/useApi'
import FinanceApprovalPolicyCard from '../FinanceApprovalPolicyCard.vue'

const save = vi.hoisted(() => vi.fn())
const createDefault = vi.hoisted(() => vi.fn())

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
vi.mock('@/composables/finance/useFinanceSettings', () => ({
  useSaveFinanceSettings: () => ({ mutateAsync: save, isPending: ref(false) }),
}))
vi.mock('@/composables/finance/useFinanceApprovals', () => ({
  useFinanceApprovalProcessBinding: () => ({
    data: ref({
      process: { id: 2, name: 'افتراضي', revision: 1, steps: [] },
      processes: [{ id: 2, name: 'افتراضي', revision: 1, steps: [] }],
      href: '/settings/apps/finance/approvals/customer_invoice/edit',
      can_manage: true,
    }),
    isPending: ref(false),
  }),
  useCreateDefaultFinanceApprovalProcess: () => ({ mutateAsync: createDefault, isPending: ref(false) }),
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
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 3,
  own_policy: null,
  pending_approval_count: 0,
  credit_limit_mode: 'off',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 0,
  can_manage: true,
  revision: 3,
}

afterEach(() => {
  save.mockReset()
  createDefault.mockReset()
  vi.unstubAllGlobals()
})

async function renderCard(settings: FinanceSettings = baseSettings, canEdit = true) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('watch', watch)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useMe', () => ({ me: ref({ id: 1, is_root_company: !settings.policy_inherited, company: { id: 1, name: 'الشركة' } }) }))

  const app = createSSRApp(FinanceApprovalPolicyCard, {
    settings,
    currency: 'SAR',
    canEdit,
    reloadSettings: async () => settings,
  })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedSettingsCard', pass)
    .component('SharedSettingRow', pass)
    .component('SharedSubCard', pass)
    .component('SharedInlineConfirm', pass)
    .component('UFormField', pass)
    .component('UAlert', defineComponent({ props: ['title'], setup: (p) => () => h('div', { 'data-alert': p.title }, p.title) }))
    .component('USelect', defineComponent({ props: ['modelValue', 'disabled'], setup: (p) => () => h('select', { disabled: p.disabled, 'data-value': p.modelValue }) }))
    .component('UInput', defineComponent({ props: ['modelValue', 'disabled'], setup: (p) => () => h('input', { value: p.modelValue, disabled: p.disabled }) }))
    .component('UButton', defineComponent({ props: ['label', 'disabled'], setup: (p) => () => h('button', { disabled: p.disabled }, p.label) }))
  return await renderToString(app)
}

describe('FinanceApprovalPolicyCard', () => {
  it('renders core policy kinds plus payroll kinds when present in settings', async () => {
    const html = await renderCard({
      ...baseSettings,
      policy: {
        ...baseSettings.policy,
        payroll_entry: { ...defaultRow },
        salary_payment: { ...defaultRow },
      },
    })
    expect(html).toContain('finance.settings.approvals.kinds.customer_invoice')
    expect(html).toContain('finance.settings.approvals.kinds.vendor_bill')
    expect(html).toContain('finance.settings.approvals.kinds.payment')
    expect(html).toContain('finance.settings.approvals.kinds.entry')
    expect(html).toContain('finance.settings.approvals.kinds.payroll_entry')
    expect(html).toContain('finance.settings.approvals.kinds.salary_payment')
    expect(html).toContain('finance.settings.approvals.fields.invoiceDateOnPost')
  })

  it('shows dormant notice when modules.approvals is off', async () => {
    const html = await renderCard({
      ...baseSettings,
      modules: { ...baseSettings.modules, approvals: false },
    })
    expect(html).toContain('finance.settings.approvals.dormantNotice')
  })

  it('shows inherited notice and branch selector when policy is inherited', async () => {
    const html = await renderCard({
      ...baseSettings,
      branch_policy: 'inherit_parent',
      policy_inherited: true,
      policy_read_only: true,
    })
    expect(html).toContain('finance.settings.approvals.branchPolicy.inheritedNotice')
    expect(html).toContain('finance-branch-policy-select')
    expect(ApiError).toBeDefined()
  })
})
