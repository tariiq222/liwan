import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import PurchaseOrderForm from '../../app/components/purchase/PurchaseOrderForm.vue'
import { storyContext } from '../support/context'
import { PURCHASE_ALL, draftOrder, meWith, vendorPicks } from './purchaseOrderFixtures'

const handlers = (...extra: ReturnType<typeof http.get>[]) => ({ msw: { handlers: { api: [
  http.get('/api/v1/me', () => HttpResponse.json(meWith(PURCHASE_ALL))),
  http.get('/api/v1/customers/pick', () => HttpResponse.json({ items: vendorPicks, total: vendorPicks.length })),
  ...extra,
] } } })
const refuse = (status: number, body: object) => handlers(http.patch('/api/v1/purchase/orders/1', () => HttpResponse.json(body, { status })))

const meta = {
  title: 'Purchase/PurchaseOrderForm',
  component: PurchaseOrderForm,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/purchase/new.vue:20', 'نموذج أمر الشراء: المورّد وموعد التوريد ومرجع المورّد والملاحظة والبنود. لا يرسل ضريبة ولا خصمًا، والسعر الفارغ يأخذ سعر شراء المنتج.'), ...handlers() },
  args: { backTo: '/purchase' },
} satisfies Meta<typeof PurchaseOrderForm>
export default meta
type Story = StoryObj<typeof meta>

export const New: Story = { name: 'أمر جديد' }
export const Edit: Story = { name: 'تعديل مسودة', args: { order: draftOrder } }
export const VendorRefused: Story = { name: 'مورّد غير متاح', args: { order: draftOrder }, parameters: refuse(422, { code: 'vendor_unavailable', message: 'vendor', field: 'vendor_id' }) }
export const ProductRefused: Story = { name: 'منتج لا يُشترى', args: { order: draftOrder }, parameters: refuse(422, { code: 'product_not_purchasable', message: 'product', field: 'lines.0.product_id' }) }
export const Conflict: Story = { name: 'تغيّر الأمر أثناء التعديل', args: { order: draftOrder }, parameters: refuse(409, { code: 'conflict', message: 'changed' }) }
