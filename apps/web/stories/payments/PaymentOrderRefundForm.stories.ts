import type { Meta, StoryObj } from '@storybook/vue3-vite'
import type { PaymentOrderDetail } from '@liwan/contracts'
import { http, HttpResponse } from 'msw'
import PaymentOrderRefundForm from '../../app/components/payments/PaymentOrderRefundForm.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const order: PaymentOrderDetail = {
  id: 103, number: 'S00103', customer: 'شركة النخيل', date: '2026-12-30T09:00:00Z', status: 'cancelled', needs_attention: false,
  currency: 'SAR', amount_total: 1150, amount_due: 0, amount_received: 1150, amount_to_refund: 1150, expires_at: null,
  lines: [], transactions: [], partial_refunds: false,
}
const identity = (capabilities: string[], writable = ['payments.enabled']) => http.get('/api/v1/me', () => HttpResponse.json({
  ...me, capabilities, platform: { ...me.platform, readable_features: ['payments.enabled'], writable_features: writable },
}))
const refunder = identity(['payments.orders.read', 'payments.refund'])
const refund = http.post('/api/v1/payments/orders/103/refunds', () => HttpResponse.json({ ...order, amount_received: 0, amount_to_refund: 0 }))
const handlers = (...api: ReturnType<typeof http.get>[]) => ({ msw: { handlers: { api } } })

const meta = {
  title: 'Payments/PaymentOrderRefundForm',
  component: PaymentOrderRefundForm,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/components/payments/PaymentOrderDetail.vue:48', 'تسجيل استرداد تم من لوحة بوابة الدفع: يظهر ما دام على الطلب مبلغ مستحق، ولا يحوّل أي مال.'),
    ...handlers(refunder, refund),
  },
  args: { order },
} satisfies Meta<typeof PaymentOrderRefundForm>
export default meta
type Story = StoryObj<typeof meta>

export const WholeAmount: Story = {}
export const PartAllowed: Story = { args: { order: { ...order, partial_refunds: true } } }
export const ThreeDecimals: Story = { args: { order: { ...order, currency: 'OMR', amount_to_refund: 23.625, partial_refunds: true } } }
export const Conflict: Story = {
  parameters: handlers(refunder, http.post('/api/v1/payments/orders/103/refunds', () => HttpResponse.json({ code: 'conflict', message: 'this refund is already recorded' }, { status: 409 }))),
}
export const Uncertain: Story = { parameters: handlers(refunder, http.post('/api/v1/payments/orders/103/refunds', () => HttpResponse.error())) }
export const NoPermission: Story = { parameters: handlers(identity(['payments.orders.read'])) }
export const ReadOnly: Story = { parameters: handlers(identity(['payments.orders.read', 'payments.refund'], [])) }
