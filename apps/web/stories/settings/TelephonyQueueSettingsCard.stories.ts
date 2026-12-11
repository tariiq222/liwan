import type { Meta, StoryObj } from '@storybook/vue3-vite'
import TelephonyQueueSettingsCard from '../../app/components/telephony/TelephonyQueueSettingsCard.vue'
import { storyContext } from '../support/context'
import { telephonyHandlers } from './telephonyHandlers'

const meta = {
  title: 'Settings/TelephonyQueueSettingsCard', component: TelephonyQueueSettingsCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/apps/telephony.vue:37', 'إعدادات الانتظار المشتركة وحالة الموظفين.') },
  args: { id: 'queueSettings', canEdit: true },
  render: args => ({ components: { TelephonyQueueSettingsCard }, setup: () => ({ args }), template: '<div class="max-w-4xl"><TelephonyQueueSettingsCard v-bind="args" /></div>' }),
} satisfies Meta<typeof TelephonyQueueSettingsCard>
export default meta
type Story = StoryObj<typeof meta>

export const Settings: Story = { name: 'الإعدادات', parameters: telephonyHandlers() }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canEdit: false }, parameters: telephonyHandlers() }
export const LoadFailed: Story = { name: 'تعذر التحميل', parameters: telephonyHandlers({ failure: true }) }
