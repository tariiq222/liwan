import type { Meta, StoryObj } from '@storybook/vue3-vite'
import type { PayableInvoice, PayableOrder, StatementPayableInvoice } from '@liwan/contracts'
import PayDocumentSummary from '../../app/components/payments/PayDocumentSummary.vue'
import { storyContext } from '../support/context'

const shared = {
  id: 2,
  merchant: 'ليوان',
  company_contact: { phone: '+966110000000', email: 'billing@liwan.example' },
  company_vat: '300000000000003',
  company_registry: '1010000001',
  currency: 'SAR',
  amount_untaxed: 14700,
  amount_tax: 2205,
  amount_total: 16905,
  tax_applies: true,
  amount_due: 16905,
  amount_paid: 0,
  status: 'payable' as const,
  receipt: null,
  last_attempt_failed: false,
  options: [],
}
const invoice: PayableInvoice = { ...shared, number: 'INV/2026/0002', due_date: '2026-10-31' }
const order: PayableOrder = { ...shared, number: 'S00017', expires_at: '2026-10-31T12:30:00Z' }

const meta = {
  title: 'Payments/PayDocumentSummary',
  component: PayDocumentSummary,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/pay/[kind]/[id]/index.vue:28', 'ما يراه الدافع من الفاتورة أو الطلب في صفحة الدفع العامة: المبلغ المستحق (بعد خصم رصيد العميل في كشف حسابه) والجهة والرقم وآخر موعد، وإجمالي المستند حين يختلف عن المستحق.'),
  },
  args: { kind: 'invoice', payable: invoice },
} satisfies Meta<typeof PayDocumentSummary>
export default meta
type Story = StoryObj<typeof meta>

export const Invoice: Story = {}
export const InvoicePaidInPart: Story = { args: { payable: { ...invoice, amount_due: 3000, amount_total: 8000 } satisfies PayableInvoice } }
export const InvoiceLessCredit: Story = { args: { payable: { ...invoice, credit: 1905, settleable: false, amount_due: 15000 } satisfies StatementPayableInvoice } }
export const InvoiceCoveredByCredit: Story = { args: { payable: { ...invoice, credit: 16905, settleable: true, amount_due: 0, status: 'covered' } satisfies StatementPayableInvoice } }
export const InvoiceNetPaidWithReceipt: Story = {
  args: {
    payable: {
      ...invoice,
      credit: 1905,
      settleable: true,
      status: 'covered',
      amount_due: 0,
      amount_paid: 15000,
      receipt: { reference: 'PAY-INV-2', paid_at: '2026-10-31T10:15:00Z', method: 'mada', method_name: 'مدى', amount: 15000 },
    } satisfies StatementPayableInvoice,
  },
}
export const InvoiceWithoutDueDate: Story = { args: { payable: { ...invoice, due_date: null } satisfies PayableInvoice } }
export const Order: Story = { args: { kind: 'order', payable: order } }
export const OrderDeposit: Story = { args: { kind: 'order', payable: { ...order, amount_due: 5000, amount_total: 16905 } satisfies PayableOrder } }
export const OrderWithoutExpiry: Story = { args: { kind: 'order', payable: { ...order, expires_at: null } satisfies PayableOrder } }
export const OrderWithoutTax: Story = { args: { kind: 'order', payable: { ...order, amount_untaxed: 16905, amount_tax: 0, tax_applies: false } satisfies PayableOrder } }
export const OrderRegisteredZeroRated: Story = { args: { kind: 'order', payable: { ...order, amount_untaxed: 16905, amount_tax: 0 } satisfies PayableOrder } }
export const InvoiceWithoutTaxPaidInPart: Story = { args: { payable: { ...invoice, amount_untaxed: 16905, amount_tax: 0, tax_applies: false, amount_due: 3000, amount_total: 16905 } satisfies PayableInvoice } }
export const InvoicePaidWithReceipt: Story = {
  args: {
    payable: {
      ...invoice,
      status: 'paid',
      amount_due: 0,
      amount_paid: 16905,
      receipt: { reference: 'PAY-INV-2', paid_at: '2026-10-31T10:15:00Z', method: 'mada', method_name: 'مدى', amount: 16905 },
    } satisfies PayableInvoice,
  },
}
