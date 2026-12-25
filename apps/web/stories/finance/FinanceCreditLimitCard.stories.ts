import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceSettingsSchema, type FinanceSettings } from '@liwan/contracts'
import { computed } from 'vue'
import FinanceCreditLimitCard from '../../app/components/finance/settings/FinanceCreditLimitCard.vue'
import { useFinanceSettings } from '../../app/composables/finance/useFinanceSettings'
import { storyContext } from '../support/context'

const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const settings = FinanceSettingsSchema.parse({
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: false },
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
  policy_source: { id: 1, name: 'شركة المثال' },
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 1,
  own_policy: null,
  pending_approval_count: 0,
  credit_limit_mode: 'warn',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 7500,
  can_manage: true,
  revision: 1,
})

const meta = {
  title: 'Finance/FinanceCreditLimitCard',
  component: FinanceCreditLimitCard,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/apps/finance/index.vue:257', 'بطاقة حدود الائتمان للعملاء في تبويب التحليل والائتمان والإقفال بإعدادات المالية: الوضع (إيقاف/تحذير/منع) والحد الافتراضي ونطاق الشركة والمستندات المتأثرة.'),
  },
  render: args => ({
    components: { FinanceCreditLimitCard },
    setup() {
      const query = useFinanceSettings()
      const current = computed(() => query.data.value ?? args.settings)
      return { args, current }
    },
    template: '<div class="max-w-2xl"><FinanceCreditLimitCard v-bind="args" :settings="current" /></div>',
  }),
} satisfies Meta<typeof FinanceCreditLimitCard>
export default meta
type Story = StoryObj<typeof meta>

function serve(initial: FinanceSettings) {
  let current = initial
  return {
    msw: {
      handlers: {
        creditLimits: [
          http.get('/api/v1/finance/settings', () => HttpResponse.json(current)),
          http.get('/api/v1/finance/settings/presets', () => HttpResponse.json({ items: [], total: 0 })),
          http.patch('/api/v1/finance/settings', async ({ request }) => {
            const body = await request.json() as {
              credit_limit_mode?: FinanceSettings['credit_limit_mode']
              credit_open_cheques?: FinanceSettings['credit_open_cheques']
              account_default_credit_limit?: number
            }
            current = {
              ...current,
              ...(body.credit_limit_mode !== undefined ? { credit_limit_mode: body.credit_limit_mode } : {}),
              ...(body.credit_open_cheques !== undefined ? { credit_open_cheques: body.credit_open_cheques } : {}),
              ...(body.account_default_credit_limit !== undefined ? { account_default_credit_limit: body.account_default_credit_limit } : {}),
              revision: current.revision + 1,
              effective_source_revision: current.effective_source_revision + 1,
            }
            return HttpResponse.json(current)
          }),
        ],
      },
    },
  }
}

export const WarnEditable: Story = {
  name: 'تحذير فقط — قابلة للتعديل رغم وراثة سياسة الموافقات',
  args: { settings: { ...settings, policy_inherited: true, policy_read_only: true, branch_policy: 'inherit_parent' }, currency: 'SAR', canEdit: true, reloadSettings: async () => settings },
  parameters: serve({ ...settings, policy_inherited: true, policy_read_only: true, branch_policy: 'inherit_parent' }),
}
export const Off: Story = {
  name: 'إيقاف الفحص',
  args: { settings: { ...settings, credit_limit_mode: 'off', account_default_credit_limit: 0 }, currency: 'SAR', canEdit: true, reloadSettings: async () => settings },
  parameters: serve({ ...settings, credit_limit_mode: 'off', account_default_credit_limit: 0 }),
}
export const Block: Story = {
  name: 'منع تأكيد الطلب',
  args: { settings: { ...settings, credit_limit_mode: 'block', account_default_credit_limit: 25000 }, currency: 'SAR', canEdit: true, reloadSettings: async () => settings },
  parameters: serve({ ...settings, credit_limit_mode: 'block', account_default_credit_limit: 25000 }),
}
export const IgnoreOpenCheques: Story = {
  name: 'عدم احتساب الشيكات غير المحصّلة',
  args: { settings: { ...settings, credit_open_cheques: 'ignore' }, currency: 'SAR', canEdit: true, reloadSettings: async () => settings },
  parameters: serve({ ...settings, credit_open_cheques: 'ignore' }),
}
const readOnly = { ...settings, can_manage: false }
export const ReadOnly: Story = {
  name: 'عرض فقط',
  args: { settings: readOnly, currency: 'SAR', canEdit: false, reloadSettings: async () => readOnly },
  parameters: serve(readOnly),
}
