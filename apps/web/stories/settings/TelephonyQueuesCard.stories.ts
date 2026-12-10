import type { Meta, StoryObj } from '@storybook/vue3-vite'
import TelephonyQueuesCard from '../../app/components/telephony/TelephonyQueuesCard.vue'
import { storyContext } from '../support/context'
import { telephonyHandlers } from './telephonyHandlers'

const meta = {
  title: 'Settings/TelephonyQueuesCard', component: TelephonyQueuesCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/apps/telephony.vue:34', 'قائمة قوائم الانتظار في إعدادات الاتصالات.') },
  args: { id: 'queues', canEdit: true },
  render: args => ({ components: { TelephonyQueuesCard }, setup: () => ({ args }), template: '<div class="max-w-4xl"><TelephonyQueuesCard v-bind="args" /></div>' }),
} satisfies Meta<typeof TelephonyQueuesCard>
export default meta
type Story = StoryObj<typeof meta>

export const Queues: Story = { name: 'قوائم', parameters: telephonyHandlers() }
export const Empty: Story = { name: 'لا قوائم', parameters: telephonyHandlers({ queues: [] }) }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canEdit: false }, parameters: telephonyHandlers() }
export const LoadFailed: Story = { name: 'تعذر التحميل', parameters: telephonyHandlers({ failure: true }) }
