import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SubscriptionsLinesPanel from '../../app/components/subscriptions/SubscriptionsLinesPanel.vue'
import { storyContext } from '../support/context'
import { activeSubscription } from './subscriptionsFixtures'

const meta = {
  title: 'Subscriptions/SubscriptionsLinesPanel',
  component: SubscriptionsLinesPanel,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/[id].vue:93', 'بنود الاشتراك للقراءة: المنتج والكمية والسعر المتفق عليه وآخر يوم مجاني والوحدات المختارة والمبلغ لكل دورة.') },
  args: { subscription: activeSubscription },
} satisfies Meta<typeof SubscriptionsLinesPanel>
export default meta
type Story = StoryObj<typeof meta>

export const Lines: Story = { name: 'بنود بوحدات وأساس فقط' }
export const Yearly: Story = { name: 'دورة سنوية', args: { subscription: { ...activeSubscription, cycle: 'yearly', amount: 15600 } } }
