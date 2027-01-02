import type { Meta, StoryObj } from '@storybook/vue3-vite'
import type { PaymentOrderItem } from '@liwan/contracts'
import PaymentOrderTable from '../../app/components/payments/PaymentOrderTable.vue'
import { storyContext } from '../support/context'

const order: PaymentOrderItem = {
  id: 1, number: 'S00041', customer: 'سارة العتيبي', date: '2026-12-30T09:00:00Z', status: 'paid', needs_attention: false,
  currency: 'SAR', amount_total: 350, amount_due: 0, amount_received: 350, amount_to_refund: 0, expires_at: null,
}
const orders: PaymentOrderItem[] = [
  order,
  { ...order, id: 2, number: 'S00040', customer: 'خالد الحربي', status: 'cancelled', needs_attention: true, amount_to_refund: 350 },
  { ...order, id: 3, number: 'S00039', customer: 'منى القحطاني', status: 'payable', amount_due: 120, amount_total: 120, amount_received: 0 },
]

const meta = {
  title: 'Payments/PaymentOrderTable',
  component: PaymentOrderTable,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/settings/apps/payments/orders/index.vue:63', 'قائمة الطلبات الإلكترونية تحت إعدادات الدفع الإلكتروني.'),
  },
  args: { orders, toFor: (id: number) => `/settings/apps/payments/orders/${id}`, emptyText: 'لا توجد طلبات إلكترونية بعد', emptyIcon: 'i-lucide-receipt-text' },
} satisfies Meta<typeof PaymentOrderTable>
export default meta
type Story = StoryObj<typeof meta>

export const Orders: Story = {}
export const Empty: Story = { args: { orders: [] } }
export const Loading: Story = { args: { orders: [], loading: true } }
export const Failed: Story = { args: { orders: [], error: new Error('unavailable') } }
