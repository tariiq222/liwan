import type { Meta, StoryObj } from '@storybook/vue3-vite'
import PurchaseOrderTable from '../../app/components/purchase/PurchaseOrderTable.vue'
import { storyContext } from '../support/context'
import { orders } from './purchaseOrderFixtures'

const meta = {
  title: 'Purchase/PurchaseOrderTable',
  component: PurchaseOrderTable,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/components/purchase/PurchaseOrderDirectory.vue:61', 'صفوف أوامر الشراء: الرقم والمورّد والتاريخ والحالة والاستلام والفوترة والإجمالي.') },
  args: { rows: orders, loading: false, error: null, recordTo: order => `/purchase/${order.id}` },
} satisfies Meta<typeof PurchaseOrderTable>
export default meta
type Story = StoryObj<typeof meta>

export const Rows: Story = { name: 'صفوف' }
export const Loading: Story = { name: 'تحميل', args: { rows: [], loading: true } }
