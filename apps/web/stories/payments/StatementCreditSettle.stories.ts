import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import StatementCreditSettle from '../../app/components/payments/StatementCreditSettle.vue'
import { statementAddress } from '../fixtures/statement'
import { storyContext } from '../support/context'

const SETTLEMENT = '/api/v1/public/payments/statements/3/invoices/12/settlement'

const meta = {
  title: 'Payments/StatementCreditSettle',
  component: StatementCreditSettle,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/components/payments/PayPanel.vue:113', 'سداد فاتورة يغطيها الرصيد بضغطة من العميل، دون خصم من بطاقته.'),
    msw: { handlers: { api: [http.post(SETTLEMENT, () => HttpResponse.json({ status: 'paid' }))] } },
  },
  args: { link: { kind: 'statement', ...statementAddress, invoiceId: 12 }, refetch: async () => {} },
} satisfies Meta<typeof StatementCreditSettle>
export default meta
type Story = StoryObj<typeof meta>

export const Ready: Story = {}
/** Pressing the button shows the refusal: the credit was used meanwhile. */
export const CreditGone: Story = {
  parameters: { msw: { handlers: { api: [http.post(SETTLEMENT, () => HttpResponse.json({ code: 'credit_unavailable', message: 'credit' }, { status: 409 }))] } } },
}
