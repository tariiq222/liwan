import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SubscriptionsCyclePanel from '../../app/components/subscriptions/SubscriptionsCyclePanel.vue'
import { storyContext } from '../support/context'
import { SUBSCRIPTIONS_ALL, foundingSubscription, subscriptionsMeWith } from './subscriptionsFixtures'

const session = http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith(SUBSCRIPTIONS_ALL)))
const meta = {
  title: 'Subscriptions/SubscriptionsCyclePanel',
  component: SubscriptionsCyclePanel,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/[id].vue:90', 'تغيير دورة الفوترة في فترة التأسيس مع السعر الجديد لكل بند.'), msw: { handlers: { api: [session, http.post('/api/v1/subscriptions/1/cycle', () => HttpResponse.json({ ...foundingSubscription, cycle: 'yearly' }))] } } },
  args: { subscription: foundingSubscription },
} satisfies Meta<typeof SubscriptionsCyclePanel>
export default meta
type Story = StoryObj<typeof meta>

export const Change: Story = { name: 'تغيير الدورة' }
export const Refused: Story = { name: 'رفض الخادم', parameters: { msw: { handlers: { api: [session, http.post('/api/v1/subscriptions/1/cycle', () => HttpResponse.json({ code: 'conflict', message: 'not founding', details: { reason: 'not_founding' } }, { status: 409 }))] } } } }
