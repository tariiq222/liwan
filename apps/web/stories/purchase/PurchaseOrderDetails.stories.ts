import type { Meta, StoryObj } from '@storybook/vue3-vite'
import PurchaseOrderDetails from '../../app/components/purchase/PurchaseOrderDetails.vue'
import { storyContext } from '../support/context'
import { draftOrder, pendingOrder, receivableOrder, rejectedOrder } from './purchaseOrderFixtures'

const meta = {
  title: 'Purchase/PurchaseOrderDetails',
  component: PurchaseOrderDetails,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/purchase/[id].vue:179', 'جانب أمر الشراء: المورّد والتواريخ وحالة الاستلام والفوترة والاعتماد والاستلامات والملاحظة.') },
  args: { order: draftOrder },
} satisfies Meta<typeof PurchaseOrderDetails>
export default meta
type Story = StoryObj<typeof meta>

export const Draft: Story = { name: 'مسودة' }
export const Pending: Story = { name: 'بانتظار الاعتماد', args: { order: pendingOrder } }
export const Rejected: Story = { name: 'مرفوض مع سبب الرفض', args: { order: rejectedOrder } }
export const Received: Story = { name: 'مع استلامات', args: { order: receivableOrder } }
