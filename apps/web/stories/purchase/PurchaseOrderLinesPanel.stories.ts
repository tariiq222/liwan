import type { Meta, StoryObj } from '@storybook/vue3-vite'
import PurchaseOrderLinesPanel from '../../app/components/purchase/PurchaseOrderLinesPanel.vue'
import { storyContext } from '../support/context'
import { draftOrder, receivableOrder } from './purchaseOrderFixtures'

const meta = {
  title: 'Purchase/PurchaseOrderLinesPanel',
  component: PurchaseOrderLinesPanel,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/purchase/[id].vue:177', 'بنود أمر الشراء للعرض مع المبالغ المحفوظة والمستلم والمفوتر والإجمالي.') },
  args: { order: draftOrder },
} satisfies Meta<typeof PurchaseOrderLinesPanel>
export default meta
type Story = StoryObj<typeof meta>

export const Lines: Story = { name: 'بنود' }
export const Received: Story = { name: 'بنود مستلمة جزئيًا', args: { order: receivableOrder } }
export const Empty: Story = { name: 'بلا بنود', args: { order: { ...draftOrder, lines: [] } } }
