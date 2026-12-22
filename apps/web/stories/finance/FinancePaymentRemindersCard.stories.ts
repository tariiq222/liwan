import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceSettingsSchema, type FinanceSettings } from '@liwan/contracts'
import { computed } from 'vue'
import FinancePaymentRemindersCard from '../../app/components/finance/settings/FinancePaymentRemindersCard.vue'
import { useFinanceSettings } from '../../app/composables/finance/useFinanceSettings'
import { storyContext } from '../support/context'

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
  credit_limit_mode: 'off',
  credit_open_cheques: 'count', vendor_withholding: 'suggest',
  account_default_credit_limit: 0,
  payment_posting_mode: 'immediate',
  approved_invoice_max_age_days: null,
  policy: {
    customer_invoice: { segregation: 'off', approval: 'off', threshold: 0, process_id: null, invoice_date_on_post: 'keep' },
    vendor_bill: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
    payment: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
    entry: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
  },
  branch_policy: 'own',
  policy_source: { id: 1, name: 'شركة المثال' },
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 1,
  own_policy: null,
  pending_approval_count: 0,
  can_manage: true,
  revision: 1,
})

const meta = {
  title: 'Finance/FinancePaymentRemindersCard',
  component: FinancePaymentRemindersCard,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/apps/finance/index.vue:151', 'بطاقة تذكيرات الدفع في تبويب أقسام إعدادات المالية: مفتاح التشغيل وجدول أيام التذكير بالنسبة لتاريخ الاستحقاق، بجانب بطاقة الشيكات المؤجلة.'),
  },
  render: args => ({
    components: { FinancePaymentRemindersCard },
    setup() {
      const query = useFinanceSettings()
      const current = computed(() => query.data.value ?? args.settings)
      return { args, current }
    },
    template: '<div class="max-w-2xl"><FinancePaymentRemindersCard v-bind="args" :settings="current" /></div>',
  }),
} satisfies Meta<typeof FinancePaymentRemindersCard>
export default meta
type Story = StoryObj<typeof meta>

function serve(initial: FinanceSettings, refuse?: { status: number, code: string, field?: string }) {
  let current = initial
  return { msw: { handlers: { settings: [
    http.get('/api/v1/finance/settings', () => HttpResponse.json(current)),
    http.patch('/api/v1/finance/settings', async ({ request }) => {
      if (refuse) return HttpResponse.json({ code: refuse.code, field: refuse.field, message: refuse.code }, { status: refuse.status })
      const patch = await request.json() as Partial<FinanceSettings>
      current = { ...current, payment_reminders_enabled: patch.payment_reminders_enabled ?? current.payment_reminders_enabled, payment_reminder_offsets: patch.payment_reminder_offsets ?? current.payment_reminder_offsets, revision: current.revision + 1 }
      return HttpResponse.json(current)
    }),
  ] } } }
}

export const Editable: Story = { name: 'قابلة للتعديل', args: { settings, canEdit: true, reloadSettings: async () => settings }, parameters: serve(settings) }
export const Enabled: Story = {
  name: 'التذكيرات مفعّلة',
  args: { settings: { ...settings, payment_reminders_enabled: true }, canEdit: true, reloadSettings: async () => settings },
  parameters: serve({ ...settings, payment_reminders_enabled: true }),
}
export const ReadOnly: Story = {
  name: 'للعرض فقط',
  args: { settings: { ...settings, can_manage: false }, canEdit: false, reloadSettings: async () => settings },
  parameters: serve({ ...settings, can_manage: false }),
}
export const RefusedSchedule: Story = {
  name: 'جدول مرفوض',
  args: { settings, canEdit: true, reloadSettings: async () => settings },
  parameters: serve(settings, { status: 422, code: 'invalid', field: 'payment_reminder_offsets' }),
}
