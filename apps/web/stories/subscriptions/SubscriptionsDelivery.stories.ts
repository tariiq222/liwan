import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SubscriptionsDelivery from '../../app/components/subscriptions/SubscriptionsDelivery.vue'
import { storyContext } from '../support/context'
import { activeSubscription, endedSubscription, foundingSubscription, suspendedSubscription } from './subscriptionsFixtures'

const meta = {
  title: 'Subscriptions/SubscriptionsDelivery',
  component: SubscriptionsDelivery,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/[id].vue:97', 'تسليم مساحة العمل: حالته وسبب تعذّره ورابطه، واستخدام كل بند، وهل يُسترد ما دُفع.') },
  args: { subscription: foundingSubscription },
} satisfies Meta<typeof SubscriptionsDelivery>
export default meta
type Story = StoryObj<typeof meta>

export const Pending: Story = { name: 'قيد التجهيز' }
export const Delivered: Story = { name: 'سُلّمت', args: { subscription: activeSubscription } }
export const Failed: Story = { name: 'تعذّر التسليم واستُحق الاسترداد', args: { subscription: suspendedSubscription } }
export const PaymentOnEnded: Story = { name: 'دفعة بعد الإنهاء', args: { subscription: endedSubscription } }
