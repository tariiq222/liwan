import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SubscriptionsStatusTags from '../../app/components/subscriptions/SubscriptionsStatusTags.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Subscriptions/SubscriptionsStatusTags',
  component: SubscriptionsStatusTags,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/components/subscriptions/SubscriptionsTable.vue:41', 'شارات حالة الاشتراك: الحالة، وتأخر السداد، وإيقاف التجديد.') },
  args: { subscription: { status: 'founding', overdue: false, renewal_stopped: false } },
} satisfies Meta<typeof SubscriptionsStatusTags>
export default meta
type Story = StoryObj<typeof meta>

export const Founding: Story = { name: 'فترة التأسيس' }
export const Active: Story = { name: 'نشط', args: { subscription: { status: 'active', overdue: false, renewal_stopped: false } } }
export const Overdue: Story = { name: 'نشط ومتأخر السداد', args: { subscription: { status: 'active', overdue: true, renewal_stopped: false } } }
export const Suspended: Story = { name: 'موقوف', args: { subscription: { status: 'suspended', overdue: false, renewal_stopped: false } } }
export const EndedStopped: Story = { name: 'منتهٍ والتجديد موقوف', args: { subscription: { status: 'ended', overdue: false, renewal_stopped: true } } }
