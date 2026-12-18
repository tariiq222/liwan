import type { Meta, StoryObj } from '@storybook/vue3-vite'
import type { FinancePaymentWithholdingLine } from '@liwan/contracts'
import PaymentWithholdingLines from '../../app/components/finance/payments/PaymentWithholdingLines.vue'
import { storyContext } from '../support/context'

const line = (kind: 'D' | 'G', stage: FinancePaymentWithholdingLine['stage'], base: number, amount: number): FinancePaymentWithholdingLine =>
  ({ tax: { id: kind === 'D' ? 31 : 32, name: kind === 'D' ? 'استقطاع 5% على الإيجار (مخصوم)' : 'استقطاع 5% على الإيجار (تتحمله الشركة)' }, kind, base, amount, currency: 'SAR', stage })

const meta = {
  title: 'Finance/PaymentWithholdingLines',
  component: PaymentWithholdingLines,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/components/finance/payments/PaymentRecordBody.vue:91', 'بنود استقطاع الدفعة في سجلها: مبلغ الدفعة والصافي للمورّد كما حسبهما الخادم، وكل بند بضريبته ومن يتحملها ومرحلته (تقديري أو فعلي أو معكوس).'),
  },
  render: args => ({
    components: { PaymentWithholdingLines },
    setup: () => ({ args }),
    template: '<div class="max-w-2xl"><PaymentWithholdingLines v-bind="args" /></div>',
  }),
} satisfies Meta<typeof PaymentWithholdingLines>
export default meta
type Story = StoryObj<typeof meta>

export const Realized: Story = { name: 'فعلي — مخصوم من المورّد', args: { amount: 1000, netAmount: 950, currency: 'SAR', lines: [line('D', 'posted', 1000, 50)] } }
export const EstimatedCompanyBorne: Story = { name: 'تقديري — تتحمله الشركة', args: { amount: 1000, netAmount: 1000, currency: 'SAR', lines: [line('G', 'estimated', 1000, 52.63)] } }
export const Mixed: Story = { name: 'مخصوم وتتحمله الشركة', args: { amount: 3000, netAmount: 2950, currency: 'SAR', lines: [line('D', 'posted', 1000, 50), line('G', 'posted', 2000, 105.26)] } }
export const Reversed: Story = { name: 'معكوس بعد إلغاء الدفعة', args: { amount: 1000, netAmount: 1000, currency: 'SAR', lines: [line('D', 'reversed', 1000, 50)] } }
