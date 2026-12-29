import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import BuyLinksCard from '../../app/components/payments/BuyLinksCard.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'
const link = { id: 1, product: { id: 4, name: 'باقة تدريب' }, customer: null, min_quantity: 1, max_quantity: 5, expires_at: '2027-01-31T12:00:00Z', state: 'active' }
const manage = http.get('/api/v1/me', () => HttpResponse.json({ ...me, capabilities: ['payments.links.manage', 'payments.settings.manage'], platform: { ...me.platform, readable_features: ['payments.enabled', 'payments.buy_links'], writable_features: ['payments.enabled', 'payments.buy_links'] } }))
const meta = {
  title: 'Payments/BuyLinksCard', component: BuyLinksCard,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/settings/apps/payments.vue:84', 'إعدادات روابط شراء المنتجات: البيانات الوصفية فقط، لا رمز الرابط في القائمة، وإلغاء بتأكيد داخل الصفحة.'), msw: { handlers: { api: [manage, http.get('/api/v1/payments/buy-links', () => HttpResponse.json({ items: [link], total: 1 })), http.post('/api/v1/payments/buy-links/1/revoke', () => HttpResponse.json({ ...link, state: 'revoked' }))] } } },
} satisfies Meta<typeof BuyLinksCard>
export default meta
type Story = StoryObj<typeof meta>
export const PublicLink: Story = {}
export const CustomerBound: Story = { parameters: { msw: { handlers: { api: [manage, http.get('/api/v1/payments/buy-links', () => HttpResponse.json({ items: [{ ...link, customer: { id: 7, name: 'عميل تجريبي' } }], total: 1 }))] } } } }
export const Empty: Story = { parameters: { msw: { handlers: { api: [manage, http.get('/api/v1/payments/buy-links', () => HttpResponse.json({ items: [], total: 0 }))] } } } }
