import type { Meta, StoryObj } from '@storybook/vue3-vite'
import TelephonyBusinessHoursSettingsCard from '../../app/components/telephony/TelephonyBusinessHoursSettingsCard.vue'
import { storyContext } from '../support/context'
import { telephonyHandlers } from './telephonyHandlers'

const meta = {
  title: 'Settings/TelephonyBusinessHoursSettingsCard', component: TelephonyBusinessHoursSettingsCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/apps/telephony.vue:37', 'ساعات عمل الشركة الحالية والأرقام الواردة التي تتبعها.') },
  args: { id: 'businessHours', canEdit: true },
  render: args => ({ components: { TelephonyBusinessHoursSettingsCard }, setup: () => ({ args }), template: '<div dir="rtl" lang="ar" class="max-w-4xl"><TelephonyBusinessHoursSettingsCard v-bind="args" /></div>' }),
} satisfies Meta<typeof TelephonyBusinessHoursSettingsCard>
export default meta
type Story = StoryObj<typeof meta>

export const Settings: Story = { name: 'ساعات العمل', parameters: telephonyHandlers() }
export const ReadOnly: Story = { name: 'للقراءة فقط', args: { canEdit: false }, parameters: telephonyHandlers() }
export const LoadFailed: Story = { name: 'تعذر التحميل', parameters: telephonyHandlers({ failure: true }) }
export const Withdrawn: Story = { name: 'الميزة غير متاحة', args: { withdrawn: true }, parameters: telephonyHandlers() }
