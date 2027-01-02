import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import BuyPanel from '../../app/components/payments/BuyPanel.vue'
import { storyContext } from '../support/context'

const prefix = '/api/v1/public/payments/buy-links'
const preview = { product_name: 'باقة تدريب', min_quantity: 1, max_quantity: 5, expires_at: '2027-01-31T12:00:00Z', customer_bound: true }
const handlers = [
  http.post(`${prefix}/preview`, () => HttpResponse.json(preview)),
  http.post(`${prefix}/challenge`, () => HttpResponse.json({ challenge_id: 'd015bc78-a4dc-4b06-b73e-771133ac16cc', resend_after: 60 })),
  http.post(`${prefix}/verify`, () => HttpResponse.json({ buyer_token: 'buyer-token-12345678901234567890' })),
  http.post(`${prefix}/quote`, async ({ request }) => {
    const body = await request.json() as { quantity: number }
    return HttpResponse.json({ quote_token: 'quote-token-12345678901234567890', quantity: body.quantity, total: body.quantity * 115, currency: 'SAR', product_name: preview.product_name })
  }),
  http.post(`${prefix}/order`, () => HttpResponse.json({ path: '/pay/order/9?access_token=order-token-1234567890' })),
]
const notSold = () => HttpResponse.json({ code: 'invalid', message: 'This product is not available for purchase.', details: { reason: 'buy_link_unavailable' } }, { status: 422 })
const meta = {
  title: 'Payments/BuyPanel', component: BuyPanel,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/pay/buy/[token].vue:15', 'شراء عام أو مرتبط بعميل: تحقق البريد، كمية صحيحة، مراجعة سعر من الخادم وتأكيد جديد عند تغيره، دون حفظ الرموز.'),
    msw: { handlers: { api: handlers } },
  },
  args: { token: 'landing-token-12345678901234567890' },
} satisfies Meta<typeof BuyPanel>
export default meta
type Story = StoryObj<typeof meta>
export const CustomerBound: Story = {}
export const PriceChanged: Story = { parameters: { msw: { handlers: { api: [...handlers.slice(0, -1), http.post(`${prefix}/order`, () => HttpResponse.json({ code: 'conflict', message: 'Price changed', details: { reason: 'price_changed' } }, { status: 409 }))] } } } }
export const PublicLink: Story = { parameters: { msw: { handlers: { api: [http.post(`${prefix}/preview`, () => HttpResponse.json({ ...preview, customer_bound: false })), ...handlers.slice(1)] } } } }
export const Expired: Story = { parameters: { msw: { handlers: { api: [http.post(`${prefix}/preview`, () => HttpResponse.json({ code: 'not_found', message: 'Not found' }, { status: 404 }))] } } } }
export const Unavailable: Story = { parameters: { msw: { handlers: { api: [http.post(`${prefix}/preview`, () => HttpResponse.json({ code: 'unavailable', message: 'Unavailable' }, { status: 503 }))] } } } }
export const NotSoldNow: Story = { parameters: { msw: { handlers: { api: [http.post(`${prefix}/preview`, notSold)] } } } }
export const NotSoldAtConfirmation: Story = { parameters: { msw: { handlers: { api: [...handlers.slice(0, -1), http.post(`${prefix}/order`, notSold)] } } } }
