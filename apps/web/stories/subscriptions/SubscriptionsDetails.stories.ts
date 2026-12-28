import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SubscriptionsDetails from '../../app/components/subscriptions/SubscriptionsDetails.vue'
import { storyContext } from '../support/context'
import { activeSubscription, endedSubscription, foundingSubscription, suspendedSubscription } from './subscriptionsFixtures'

const meta = {
  title: 'Subscriptions/SubscriptionsDetails',
  component: SubscriptionsDetails,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/[id].vue:103', 'تفاصيل الاشتراك: العميل والبائع والمسؤول والدورة وكل تاريخ يحرّكه.') },
  args: { subscription: foundingSubscription },
} satisfies Meta<typeof SubscriptionsDetails>
export default meta
type Story = StoryObj<typeof meta>

export const Founding: Story = { name: 'فترة التأسيس' }
export const Active: Story = { name: 'نشط', args: { subscription: activeSubscription } }
export const Suspended: Story = { name: 'موقوف', args: { subscription: suspendedSubscription } }
export const Ended: Story = { name: 'منتهٍ', args: { subscription: endedSubscription } }
