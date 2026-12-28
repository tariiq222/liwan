import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SubscriptionsCharges from '../../app/components/subscriptions/SubscriptionsCharges.vue'
import { storyContext } from '../support/context'
import { activeSubscription, foundingSubscription, overdueSubscription } from './subscriptionsFixtures'

const meta = {
  title: 'Subscriptions/SubscriptionsCharges',
  component: SubscriptionsCharges,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/[id].vue:100', 'رسوم الاشتراك: فترة كل رسم وتاريخ استحقاقه وفاتورته وكيف سُوّي.') },
  args: { subscription: overdueSubscription },
} satisfies Meta<typeof SubscriptionsCharges>
export default meta
type Story = StoryObj<typeof meta>

export const Overdue: Story = { name: 'رسم مدفوع ورسم مفوتر' }
export const Settled: Story = { name: 'رسم مدفوع', args: { subscription: activeSubscription } }
export const Manual: Story = { name: 'مستردّ وسُوّي يدويًا', args: { subscription: { ...activeSubscription, charges: [{ ...activeSubscription.charges[0]!, settlement: 'manual', refunded_on: '2026-12-02' }, { ...activeSubscription.charges[0]!, id: 33, sequence: 1, settlement: 'manual', refunded_on: null, invoice_id: null, invoiced_on: null }] } } }
export const None: Story = { name: 'بلا رسوم', args: { subscription: foundingSubscription } }
