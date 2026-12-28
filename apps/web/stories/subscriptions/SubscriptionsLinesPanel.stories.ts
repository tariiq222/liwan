import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SubscriptionsLinesPanel from '../../app/components/subscriptions/SubscriptionsLinesPanel.vue'
import { storyContext } from '../support/context'
import { activeSubscription } from './subscriptionsFixtures'

const meta = {
  title: 'Subscriptions/SubscriptionsLinesPanel',
  component: SubscriptionsLinesPanel,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/[id].vue:93', 'بنود الاشتراك للقراءة: المنتج والكمية والسعر المتفق عليه وآخر يوم مجاني وما يشمله من التطبيق (كامله أو الأساس فقط أو وحدات مختارة) والمبلغ لكل دورة.') },
  args: { subscription: activeSubscription },
} satisfies Meta<typeof SubscriptionsLinesPanel>
export default meta
type Story = StoryObj<typeof meta>

export const Lines: Story = { name: 'تطبيق كامل ووحدات مختارة' }
export const BaseOnly: Story = { name: 'الأساس فقط', args: { subscription: { ...activeSubscription, lines: activeSubscription.lines.map(line => ({ ...line, options: [] })) } } }
export const Yearly: Story = { name: 'دورة سنوية', args: { subscription: { ...activeSubscription, cycle: 'yearly', amount: 15600 } } }
