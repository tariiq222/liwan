import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceSettingsSchema, type FinanceSettings } from '@liwan/contracts'
import FinanceApprovalPolicyCard from '../../app/components/finance/settings/FinanceApprovalPolicyCard.vue'
import { storyContext } from '../support/context'

const activePolicy = {
  customer_invoice: { segregation: 'creator_cannot_post' as const, approval: 'above_threshold' as const, threshold: 10000, process_id: 2, invoice_date_on_post: 'set_at_post' as const },
  vendor_bill: { segregation: 'create_approve_post' as const, approval: 'always' as const, threshold: 0, process_id: 3 },
  payment: { segregation: 'creator_cannot_post' as const, approval: 'off' as const, threshold: 0, process_id: null },
  entry: { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null },
}

const activeSettings = FinanceSettingsSchema.parse({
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
  payment_posting_mode: 'draft_then_post',
  approved_invoice_max_age_days: 7,
  policy: activePolicy,
  branch_policy: 'own',
  policy_source: { id: 1, name: 'شركة المثال' },
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 2,
  own_policy: null,
  pending_approval_count: 1,
  credit_limit_mode: 'warn',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 5000,
  can_manage: true,
  revision: 2,
})

const inheritedSettings = FinanceSettingsSchema.parse({
  ...activeSettings,
  branch_policy: 'inherit_parent',
  policy_source: { id: 1, name: 'الشركة الرئيسية' },
  policy_inherited: true,
  policy_read_only: true,
  own_policy: {
    payment_posting_mode: 'immediate',
    approved_invoice_max_age_days: null,
    policy: {
      customer_invoice: { segregation: 'off', approval: 'off', threshold: 0, process_id: null, invoice_date_on_post: 'keep' },
      vendor_bill: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
      payment: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
      entry: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
    },
  },
})

const dormantSettings = FinanceSettingsSchema.parse({
  ...activeSettings,
  modules: { ...activeSettings.modules, approvals: false },
})

const handlers = {
  msw: {
    handlers: {
      approvals: [
        http.get('/api/v1/finance/approval-processes/:kind', ({ params }) => HttpResponse.json({
          process: params.kind === 'customer_invoice' ? { id: 2, name: 'اعتماد فواتير العملاء', revision: 1, steps: [] } : null,
          processes: [
            { id: 2, name: 'اعتماد فواتير العملاء', revision: 1, steps: [] },
            { id: 3, name: 'اعتماد فواتير الموردين', revision: 1, steps: [] },
          ],
          href: `/settings/apps/finance/approvals/${String(params.kind)}/edit`,
          can_manage: true,
        })),
      ],
    },
  },
}

const meta = {
  title: 'Finance/FinanceApprovalPolicyCard',
  component: FinanceApprovalPolicyCard,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/apps/finance/index.vue:249', 'بطاقة سياسات الموافقات وفصل المهام لكل نوع مستند في تبويب الأقسام بإعدادات المالية.'),
    ...handlers,
  },
  args: {
    settings: activeSettings,
    currency: 'SAR',
    canEdit: true,
    reloadSettings: async () => activeSettings,
  },
} satisfies Meta<typeof FinanceApprovalPolicyCard>
export default meta
type Story = StoryObj<typeof meta>

export const ActiveEditable: Story = { name: 'مفعّلة وقابلة للتعديل' }
export const DormantApprovalsOff: Story = { name: 'قسم الموافقات مطفأ', args: { settings: dormantSettings } }
export const InheritedBranch: Story = { name: 'فرع يرث من الشركة الأم', args: { settings: inheritedSettings } }
export const ReadOnly: Story = { name: 'عرض فقط', args: { settings: { ...activeSettings, can_manage: false }, canEdit: false } }
