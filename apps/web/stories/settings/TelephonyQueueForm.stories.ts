import type { Meta, StoryObj } from '@storybook/vue3-vite'
import TelephonyQueueForm from '../../app/components/telephony/TelephonyQueueForm.vue'
import { storyContext } from '../support/context'
import { telephonyHandlers, telephonyQueues } from './telephonyHandlers'

const meta = {
  title: 'Settings/TelephonyQueueForm', component: TelephonyQueueForm,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/apps/telephony/queues/[id]/edit.vue:82', 'نموذج إنشاء قائمة انتظار وتعديلها.') },
  args: { backTo: '/settings/apps/telephony#queues' },
  render: args => ({ components: { TelephonyQueueForm }, setup: () => ({ args }), template: '<div class="max-w-4xl"><TelephonyQueueForm v-bind="args" /></div>' }),
} satisfies Meta<typeof TelephonyQueueForm>
export default meta
type Story = StoryObj<typeof meta>

export const Create: Story = { name: 'إنشاء', parameters: telephonyHandlers() }
export const Edit: Story = { name: 'تعديل', args: { queue: telephonyQueues[0] }, parameters: telephonyHandlers() }
export const LoadFailed: Story = { name: 'تعذر التحميل', parameters: telephonyHandlers({ failure: true }) }

export const Callback: Story = { name: 'Callback consent', args: { callbackAvailable: true, queue: { ...telephonyQueues[0]!, callbackEnabled: true, callbackPromptId: 4 } }, parameters: telephonyHandlers() }
export const WaitEstimate: Story = { name: 'إعلان مدة الانتظار من البيانات الفعلية', args: { queue: { ...telephonyQueues[0]!, positionAnnouncement: false, waitTimeAnnouncement: true } }, parameters: telephonyHandlers() }
