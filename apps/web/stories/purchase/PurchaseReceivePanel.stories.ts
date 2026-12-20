import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import PurchaseReceivePanel from '../../app/components/purchase/PurchaseReceivePanel.vue'
import { storyContext } from '../support/context'
import { receivableOrder } from './purchaseOrderFixtures'

const receive = http.post('/api/v1/purchase/orders/4/receive', () => HttpResponse.json({ ...receivableOrder, revision: 2 }))
const overReceipt = http.post('/api/v1/purchase/orders/4/receive', () => HttpResponse.json({ code: 'over_receipt', message: 'over', field: 'lines.0.quantity' }, { status: 422 }))

const meta = {
  title: 'Purchase/PurchaseReceivePanel',
  component: PurchaseReceivePanel,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/purchase/[id].vue:176', 'لوحة الاستلام داخل صفحة الأمر: كمية لكل بند متبقٍّ، تبدأ بكامل المتبقي، دون نافذة منبثقة.'), msw: { handlers: { api: [receive] } } },
  args: { order: receivableOrder },
} satisfies Meta<typeof PurchaseReceivePanel>
export default meta
type Story = StoryObj<typeof meta>

export const Remaining: Story = { name: 'بند متبقٍّ' }
export const Completed: Story = { name: 'لا شيء متبقٍّ', args: { order: { ...receivableOrder, lines: receivableOrder.lines.map(line => ({ ...line, received_quantity: line.quantity })) } } }
export const OverReceipt: Story = { name: 'استلام أكبر من المتبقي', parameters: { msw: { handlers: { api: [overReceipt] } } } }
