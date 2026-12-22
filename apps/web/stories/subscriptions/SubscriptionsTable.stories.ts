import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SubscriptionsTable from '../../app/components/subscriptions/SubscriptionsTable.vue'
import { storyContext } from '../support/context'
import { subscriptionRows } from './subscriptionsFixtures'

const meta = {
  title: 'Subscriptions/SubscriptionsTable',
  component: SubscriptionsTable,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/components/subscriptions/SubscriptionsDirectory.vue:57', 'صفوف الاشتراكات: الرقم والعميل والحالة والدورة والتواريخ والمبلغ.') },
  args: { rows: subscriptionRows, loading: false, error: null, recordTo: subscription => `/subscriptions/${subscription.id}` },
} satisfies Meta<typeof SubscriptionsTable>
export default meta
type Story = StoryObj<typeof meta>

export const Rows: Story = { name: 'صفوف' }
export const Loading: Story = { name: 'تحميل', args: { rows: [], loading: true } }
