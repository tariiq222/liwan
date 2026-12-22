import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceSettingsPatchSchema, FinanceSettingsSchema, type FinanceSettings } from '@liwan/contracts'
import { computed } from 'vue'
import FinanceBankReconcileCard from '../../app/components/finance/settings/FinanceBankReconcileCard.vue'
import { useFinanceSettings } from '../../app/composables/finance/useFinanceSettings'
import { storyContext } from '../support/context'

const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const settings = FinanceSettingsSchema.parse({
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: false },
  cheques_postdated: 'off',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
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
  credit_limit_mode: 'off',
  account_default_credit_limit: 0,
  can_manage: true,
  revision: 1,
})

const meta = {
  title: 'Finance/FinanceBankReconcileCard', component: FinanceBankReconcileCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/apps/finance/index.vue:148', 'نطاق المطابقة التلقائية لكشف الحساب البنكي (المؤكدة فقط أو مع اقتراح القواعد للمراجعة)، في تبويب الأقسام بإعدادات المالية.') },
  render: args => ({
    components: { FinanceBankReconcileCard },
    setup() {
      const query = useFinanceSettings()
      const current = computed(() => query.data.value ?? args.settings)
      return { args, current }
    },
    template: '<div class="max-w-2xl"><FinanceBankReconcileCard v-bind="args" :settings="current" /></div>',
  }),
} satisfies Meta<typeof FinanceBankReconcileCard>
export default meta
type Story = StoryObj<typeof meta>

function serve(initial: FinanceSettings) {
  let current = initial
  return { msw: { handlers: { settings: [
    http.get('/api/v1/finance/settings', () => HttpResponse.json(current)),
    http.patch('/api/v1/finance/settings', async ({ request }) => {
      const { modules, policy, revision, effective_source_revision: _src, confirm_own: _confirm, ...policies } = FinanceSettingsPatchSchema.parse(await request.json())
      current = {
        ...current,
        ...policies,
        modules: { ...current.modules, ...modules },
        ...(policy ? { policy: { ...current.policy, ...Object.fromEntries(Object.entries(policy).map(([k, v]) => [k, { ...current.policy[k as keyof typeof current.policy], ...v }])) } as FinanceSettings['policy'] } : {}),
        revision: revision + 1,
      }
      return HttpResponse.json(current)
    }),
  ] } } }
}

export const Editable: Story = {
  name: 'المؤكدة فقط',
  args: { settings, canEdit: true, reloadSettings: async () => settings },
  parameters: serve(settings),
}
const reviewSettings = { ...settings, auto_match_scope: 'rules_with_review' as const }
export const WithReview: Story = {
  name: 'مع اقتراح القواعد',
  args: { settings: reviewSettings, canEdit: true, reloadSettings: async () => reviewSettings },
  parameters: serve(reviewSettings),
}
const readOnlySettings = { ...settings, can_manage: false }
export const ReadOnly: Story = {
  name: 'عرض فقط',
  args: { settings: readOnlySettings, canEdit: false, reloadSettings: async () => readOnlySettings },
  parameters: serve(readOnlySettings),
}
