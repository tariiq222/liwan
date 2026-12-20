import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import PurchaseOrderDirectory from '../../app/components/purchase/PurchaseOrderDirectory.vue'
import { __getRouter } from '../../.storybook/nuxt-shims'
import { storyContext } from '../support/context'
import { meWith, orders } from './purchaseOrderFixtures'

const reader = http.get('/api/v1/me', () => HttpResponse.json(meWith(['purchase.orders.read'])))
const manager = http.get('/api/v1/me', () => HttpResponse.json(meWith(['purchase.orders.read', 'purchase.orders.manage'])))
const list = http.get('/api/v1/purchase/orders', () => HttpResponse.json({ items: orders, total: orders.length }))
const empty = http.get('/api/v1/purchase/orders', () => HttpResponse.json({ items: [], total: 0 }))
const at = (path: string) => async () => { await __getRouter()!.replace(path); return {} }

const meta = {
  title: 'Purchase/PurchaseOrderDirectory',
  component: PurchaseOrderDirectory,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/purchase/index.vue:17', 'بطاقة المشتريات: البحث والحالة والاستلام والفوترة والصفحة، وكلها في عنوان الصفحة.'),
    msw: { handlers: { api: [reader, list] } },
  },
} satisfies Meta<typeof PurchaseOrderDirectory>
export default meta
type Story = StoryObj<typeof meta>

export const Rows: Story = { name: 'أوامر الشراء', loaders: [at('/purchase')] }
export const Confirmed: Story = { name: 'المؤكدة وبانتظار الاستلام', loaders: [at('/purchase?state=confirmed&receipt=partial')] }
export const Empty: Story = { name: 'لا أوامر (مع زر الإنشاء)', loaders: [at('/purchase')], parameters: { msw: { handlers: { api: [manager, empty] } } } }
export const NoResults: Story = { name: 'لا نتائج للبحث', loaders: [at('/purchase?q=x')], parameters: { msw: { handlers: { api: [reader, empty] } } } }
export const Failed: Story = { name: 'فشل التحميل', loaders: [at('/purchase')], parameters: { msw: { handlers: { api: [reader, http.get('/api/v1/purchase/orders', () => HttpResponse.json({ code: 'unavailable', message: 'down' }, { status: 503 }))] } } } }
export const Forbidden: Story = { name: 'بلا صلاحية', parameters: { msw: { handlers: { api: [http.get('/api/v1/me', () => HttpResponse.json(meWith([])))] } } } }
