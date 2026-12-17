import type { Meta, StoryObj } from '@storybook/vue3-vite'
import type { FinancePaymentWithholdingBlocker, FinancePaymentWithholdingLine } from '@liwan/contracts'
import PaymentWithholdingPreview from '../../app/components/finance/payments/PaymentWithholdingPreview.vue'
import { storyContext } from '../support/context'

const line = (kind: 'D' | 'G', stage: FinancePaymentWithholdingLine['stage'], base: number, amount: number): FinancePaymentWithholdingLine =>
  ({ tax: { id: kind === 'D' ? 31 : 32, name: kind === 'D' ? 'استقطاع 5% على الإيجار (مخصوم)' : 'استقطاع 5% على الإيجار (تتحمله الشركة)' }, kind, base, amount, currency: 'SAR', stage })

const meta = {
  title: 'Finance/PaymentWithholdingPreview',
  component: PaymentWithholdingPreview,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/components/finance/payments/PaymentForm.vue:160', 'معاينة الخادم لاستقطاع دفعة مورّد في نموذج الدفع: مبلغ الدفعة وما يستلمه المورّد وبنود الاستقطاع، وأسباب الرفض مع طريق المعالجة. لا حساب ضريبي في المتصفح.'),
  },
  render: args => ({
    components: { PaymentWithholdingPreview },
    setup: () => ({ args }),
    template: '<div class="max-w-2xl"><PaymentWithholdingPreview v-bind="args" /></div>',
  }),
} satisfies Meta<typeof PaymentWithholdingPreview>
export default meta
type Story = StoryObj<typeof meta>

const bill = (id: number, name: string) => ({ id, name, move_type: 'in_invoice' as const, state: 'posted' as const, partner: { id: 5, name: 'شركة برلين للمعدات' }, currency: 'SAR', amount_residual: 1000 })
const base = { state: 'ready' as const, error: null, invoices: [bill(10, 'BILL/2026/0010'), bill(11, 'BILL/2026/0011')], canManageInvoices: true, canReadTaxes: true, canManageTaxes: true }
const preview = { amount: 1000, net_amount: 950, currency: 'SAR', withholding_lines: [line('D', 'estimated', 1000, 50)], blockers: [] }
const details = { invoice_ids: [], lines: {}, setup: [], full_amount: null, partner_ids: [] }
const blocked = (...blockers: FinancePaymentWithholdingBlocker[]) => ({ ...preview, withholding_lines: [], blockers })
const required: FinancePaymentWithholdingBlocker = { code: 'withholding_required', details: { ...details, invoice_ids: [11], lines: { 11: [0, 2] } } }
const setup: FinancePaymentWithholdingBlocker = { code: 'withholding_setup_missing', details: { ...details, invoice_ids: [10], setup: ['tax_active', 'withholding_sequence_id', 'tax_cash_basis_journal_id'] } }
const split: FinancePaymentWithholdingBlocker = { code: 'withholding_split_required', details: { ...details, invoice_ids: [10, 11], full_amount: 2000 } }

export const Deducted: Story = { name: 'مخصوم من المورّد', args: { ...base, preview } }
export const CompanyBorne: Story = {
  name: 'تتحمله الشركة — يستلم المورّد كامل المبلغ',
  args: { ...base, preview: { ...preview, net_amount: 1000, withholding_lines: [line('G', 'estimated', 1000, 52.63)] } },
}
export const RequiredBlocker: Story = { name: 'مرفوض — الاستقطاع مطلوب (الفاتورة المعنية وحدها)', args: { ...base, preview: blocked(required) } }
export const SetupBlocker: Story = { name: 'مرفوض — إعداد ناقص مع علاج كل مشكلة', args: { ...base, preview: blocked(setup) } }
export const SplitBlocker: Story = { name: 'مرفوض — دفع جزئي لعدة فواتير', args: { ...base, preview: blocked(split) } }
export const BlockersWithoutRights: Story = { name: 'مرفوض — بلا صلاحية المعالجة', args: { ...base, canManageInvoices: false, canReadTaxes: false, canManageTaxes: false, preview: blocked(required, setup) } }
export const PreviewFailed: Story = { name: 'تعذّرت المعاينة — لا تسجيل قبل إعادة المحاولة', args: { ...base, state: 'failed', preview: null, error: new Error('network') } }
