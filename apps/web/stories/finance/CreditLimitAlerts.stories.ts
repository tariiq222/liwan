import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { storyContext } from '../support/context'

// The non-blocking and blocking credit-limit alerts of CL1 as they appear on the records: the sales order warning after a
// warn-mode confirmation, the translated refusal that keeps the quote editable in block mode, the customer-invoice
// warning after posting, and the stale-limit notice of the partner editor. The texts come from the owning locale keys.
const meta = {
  title: 'Finance/CreditLimitAlerts',
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('unused', 'تنبيهات حدود الائتمان: تحذير تأكيد الطلب، رفض التأكيد في وضع المنع، تحذير ترحيل فاتورة العميل، وتعارض تعديل حد جهة التعامل.'),
  },
} satisfies Meta
export default meta
type Story = StoryObj<typeof meta>

const renderAlert = (template: string) => () => ({
  setup() {
    const { t } = useI18n()
    return { t }
  },
  template: `<div class="mx-auto max-w-2xl">${template}</div>`,
})

export const SalesWarn: Story = {
  name: 'تأكيد طلب مع تحذير (وضع التحذير)',
  render: renderAlert(`<UAlert role="status" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('sales.record.creditWarningTitle')" :description="t('sales.record.creditWarningBody')" />`),
}
export const SalesBlocked: Story = {
  name: 'رفض تأكيد الطلب (وضع المنع)',
  render: renderAlert(`<UAlert role="alert" color="error" variant="subtle" :title="t('sales.record.actionError')" :description="t('sales.errors.creditLimitExceeded')" />`),
}
export const InvoiceWarn: Story = {
  name: 'ترحيل فاتورة عميل مع تحذير',
  render: renderAlert(`<UAlert role="status" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('financeDocuments.record.creditWarningTitle')" :description="t('financeDocuments.record.creditWarningBody')" />`),
}
export const PartnerConflict: Story = {
  name: 'تعارض تعديل حد الائتمان',
  render: renderAlert(`<UAlert role="alert" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('finance.partners.creditLimit.conflictTitle')" :description="t('finance.partners.creditLimit.conflictBody')">
    <template #actions><UButton type="button" color="primary" size="sm" icon="i-lucide-refresh-cw" :label="t('finance.partners.creditLimit.reload')" /></template>
  </UAlert>`),
}
