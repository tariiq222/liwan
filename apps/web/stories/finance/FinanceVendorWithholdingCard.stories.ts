import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceSettingsSchema, type FinanceSettings } from '@liwan/contracts'
import { computed } from 'vue'
import FinanceVendorWithholdingCard from '../../app/components/finance/settings/FinanceVendorWithholdingCard.vue'
import { useFinanceSettings } from '../../app/composables/finance/useFinanceSettings'
import { storyContext } from '../support/context'

const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const settings = FinanceSettingsSchema.parse({
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: false },
  cheques_postdated: 'off',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  credit_open_cheques: 'count',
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
  vendor_withholding: 'suggest',
  account_default_credit_limit: 7500,
  can_manage: true,
  revision: 1,
})

const meta = {
  title: 'Finance/FinanceVendorWithholdingCard',
  component: FinanceVendorWithholdingCard,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/apps/finance/index.vue:250', 'بطاقة الاستقطاع من الموردين في قسم الإعداد بإعدادات المالية: الأوضاع الثلاثة (إيقاف/اقتراح/إلزام) وأثر كل منها على الفواتير غير المدفوعة ونطاق الشركة ورابط ضرائب الاستقطاع المؤرشفة.'),
  },
  render: args => ({
    components: { FinanceVendorWithholdingCard },
    setup() {
      const query = useFinanceSettings()
      const current = computed(() => query.data.value ?? args.settings)
      return { args, current }
    },
    template: '<div class="max-w-2xl"><FinanceVendorWithholdingCard v-bind="args" :settings="current" /></div>',
  }),
} satisfies Meta<typeof FinanceVendorWithholdingCard>
export default meta
type Story = StoryObj<typeof meta>

function serve(initial: FinanceSettings) {
  let current = initial
  return {
    msw: {
      handlers: {
        vendorWithholding: [
          http.get('/api/v1/finance/settings', () => HttpResponse.json(current)),
          http.get('/api/v1/finance/settings/presets', () => HttpResponse.json({ items: [], total: 0 })),
          http.patch('/api/v1/finance/settings', async ({ request }) => {
            const body = await request.json() as { vendor_withholding?: FinanceSettings['vendor_withholding'] }
            current = {
              ...current,
              ...(body.vendor_withholding !== undefined ? { vendor_withholding: body.vendor_withholding } : {}),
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

export const Suggest: Story = {
  name: 'اقتراح — قابلة للتعديل',
  args: { settings, canEdit: true, canReadTaxes: true, reloadSettings: async () => settings },
  parameters: serve(settings),
}
const enforce = { ...settings, vendor_withholding: 'enforce' as const }
export const Enforce: Story = {
  name: 'إلزام الاستقطاع قبل الدفع',
  args: { settings: enforce, canEdit: true, canReadTaxes: true, reloadSettings: async () => enforce },
  parameters: serve(enforce),
}
const off = { ...settings, vendor_withholding: 'off' as const }
export const Off: Story = {
  name: 'إيقاف',
  args: { settings: off, canEdit: true, canReadTaxes: true, reloadSettings: async () => off },
  parameters: serve(off),
}
const readOnly = { ...enforce, can_manage: false }
export const ReadOnlyWithoutTaxes: Story = {
  name: 'عرض فقط بلا صلاحية الضرائب',
  args: { settings: readOnly, canEdit: false, canReadTaxes: false, reloadSettings: async () => readOnly },
  parameters: serve(readOnly),
}
