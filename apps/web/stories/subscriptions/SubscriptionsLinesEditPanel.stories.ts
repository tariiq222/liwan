import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { ProductPickListSchema } from '@liwan/contracts'
import SubscriptionsLinesEditPanel from '../../app/components/subscriptions/SubscriptionsLinesEditPanel.vue'
import { storyContext } from '../support/context'
import { SUBSCRIPTIONS_ALL, activeSubscription, foundingSubscription, subscriptionsMeWith } from './subscriptionsFixtures'

const currency = { id: 2, name: 'SAR', symbol: 'ر.س' }
const pick = (id: number, name: string, unit: number) => ({ id, name, type: 'service', unit_price: unit, amount_untaxed: unit, amount_tax: unit * 0.15, amount_total: unit * 1.15, currency })
const picks = ProductPickListSchema.parse({ items: [pick(21, 'تطبيق إدارة العملاء', 90), pick(22, 'تطبيق الموارد البشرية', 400)], total: 2 })
const session = http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith([...SUBSCRIPTIONS_ALL, 'products.read'])))
const pickProducts = http.get('/api/v1/products/pick', () => HttpResponse.json(picks))

const meta = {
  title: 'Subscriptions/SubscriptionsLinesEditPanel',
  component: SubscriptionsLinesEditPanel,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/[id].vue:91', 'تعديل بنود الاشتراك مع السبب، لاشتراك في فترة التأسيس أو نشط.'), msw: { handlers: { api: [session, pickProducts, http.put('/api/v1/subscriptions/1/lines', () => HttpResponse.json(foundingSubscription))] } } },
  args: { subscription: foundingSubscription },
} satisfies Meta<typeof SubscriptionsLinesEditPanel>
export default meta
type Story = StoryObj<typeof meta>

export const Founding: Story = { name: 'في فترة التأسيس' }
export const Active: Story = { name: 'اشتراك نشط (يسري من الفاتورة القادمة)', args: { subscription: activeSubscription } }
export const Refused: Story = { name: 'رفض الخادم', parameters: { msw: { handlers: { api: [session, pickProducts, http.put('/api/v1/subscriptions/1/lines', () => HttpResponse.json({ code: 'conflict', message: 'invoiced', details: { reason: 'charge_invoiced' } }, { status: 409 }))] } } } }
