import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import BuyLinkForm from '../../app/components/payments/BuyLinkForm.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'
const link = { id: 1, product: { id: 4, name: 'باقة تدريب' }, customer: null, min_quantity: 1, max_quantity: 5, expires_at: '2027-01-31T12:00:00Z', state: 'active' }
const handlers = [
  http.get('/api/v1/me', () => HttpResponse.json({ ...me, capabilities: ['payments.links.manage', 'payments.settings.manage'], platform: { ...me.platform, readable_features: ['payments.enabled', 'payments.buy_links'], writable_features: ['payments.enabled', 'payments.buy_links'] } })),
  http.get('/api/v1/payments/buy-links', () => HttpResponse.json({ items: [], total: 0 })),
  http.get('/api/v1/payments/buy-links/options', ({ request }) => HttpResponse.json({ items: new URL(request.url).searchParams.get('kind') === 'product' ? [{ id: 4, name: 'باقة تدريب' }] : [{ id: 7, name: 'عميل تجريبي' }], total: 1 })),
  http.post('/api/v1/payments/buy-links', () => HttpResponse.json({ link, path: '/pay/buy/landing-token-12345678901234567890' })),
]
const meta = {
  title: 'Payments/BuyLinkForm', component: BuyLinkForm,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/settings/apps/payments/buy-links/new.vue:10', 'إنشاء رابط عام أو مرتبط بعميل مع حدود الكمية والانتهاء، ثم عرض العنوان للنسخ مرة واحدة.'), msw: { handlers: { api: handlers } } },
} satisfies Meta<typeof BuyLinkForm>
export default meta
type Story = StoryObj<typeof meta>
export const Create: Story = {}
