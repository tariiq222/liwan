import type { Meta, StoryObj } from '@storybook/vue3-vite'
import type { PaymentOrderDetail as OrderDetail } from '@liwan/contracts'
import { http, HttpResponse } from 'msw'
import PaymentOrderDetail from '../../app/components/payments/PaymentOrderDetail.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const order: OrderDetail = {
  id: 103, number: 'S00103', customer: 'شركة النخيل', date: '2026-12-30T09:00:00Z', status: 'cancelled', needs_attention: false,
  currency: 'SAR', amount_total: 1150, amount_due: 0, amount_received: 750, amount_to_refund: 750, expires_at: null,
  lines: [{ name: 'خدمة استشارية', quantity: 2, amount: 1000 }, { name: 'تقرير مكتوب', quantity: 1, amount: 150 }],
  transactions: [
    { id: 1, kind: 'payment', state: 'done', amount: 1150, provider: 'Paymob', reference: 'PMB-1030', date: '2026-12-30T09:05:00Z' },
    { id: 2, kind: 'refund', state: 'done', amount: 400, provider: 'Paymob', reference: 'PMB-R-77', date: '2026-12-31T10:00:00Z' },
  ],
  partial_refunds: true,
}
const refunder = http.get('/api/v1/me', () => HttpResponse.json({
  ...me, capabilities: ['payments.orders.read', 'payments.refund'], platform: { ...me.platform, readable_features: ['payments.enabled'], writable_features: ['payments.enabled'] },
}))

const meta = {
  title: 'Payments/PaymentOrderDetail',
  component: PaymentOrderDetail,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/settings/apps/payments/orders/[id].vue:45', 'محتوى سجل الطلب الإلكتروني: خصائصه، وتسجيل الاسترداد عند وجود مبلغ مستحق، وبنوده، وحركات المال.'),
    msw: { handlers: { api: [refunder] } },
  },
  args: { order },
  render: args => ({ components: { PaymentOrderDetail }, setup: () => ({ args }), template: '<div class="grid gap-(--liwan-gap-card)"><PaymentOrderDetail v-bind="args" /></div>' }),
} satisfies Meta<typeof PaymentOrderDetail>
export default meta
type Story = StoryObj<typeof meta>

export const RefundDue: Story = {}
export const NothingDue: Story = { args: { order: { ...order, status: 'paid', amount_received: 1150, amount_to_refund: 0, transactions: order.transactions.slice(0, 1) } } }
export const AwaitingPayment: Story = { args: { order: { ...order, status: 'payable', amount_due: 1150, amount_received: 0, amount_to_refund: 0, transactions: [] } } }
