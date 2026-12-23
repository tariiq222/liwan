import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SubscriptionsLinesEditPanel from '../../app/components/subscriptions/SubscriptionsLinesEditPanel.vue'
import { storyContext } from '../support/context'
import { SUBSCRIPTIONS_ALL, activeSubscription, foundingSubscription, subscriptionProductPicks, subscriptionsMeWith } from './subscriptionsFixtures'

const session = http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith([...SUBSCRIPTIONS_ALL, 'products.read'])))
const pickProducts = http.get('/api/v1/products/pick', () => HttpResponse.json(subscriptionProductPicks))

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
