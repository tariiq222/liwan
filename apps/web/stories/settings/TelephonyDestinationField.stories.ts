import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import TelephonyDestinationField from '../../app/components/telephony/TelephonyDestinationField.vue'
import { destinationDraft, type DestinationChoice } from '../../app/composables/telephony/destinationDraft'
import { storyContext } from '../support/context'

const meta = {
  title: 'Settings/TelephonyDestinationField', component: TelephonyDestinationField,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/telephony/TelephonyQueueForm.vue:354', 'وجهة المكالمة: النوع ثم الهدف.') },
  args: {
    modelValue: destinationDraft(null, 'hangup'),
    name: 'destination',
    label: 'الوجهة البديلة',
    types: ['extension', 'queue', 'announcement', 'external', 'hangup'],
    announcements: ['unavailable', 'try_later', 'closed'],
    extensions: [{ value: '10', label: '1001 · أحمد السالم' }],
    queues: [{ value: '8', label: '6000 · خدمة العملاء' }],
  },
  render: args => ({
    components: { TelephonyDestinationField },
    setup: () => ({ args, value: ref(args.modelValue) }),
    template: '<div class="max-w-2xl"><TelephonyDestinationField v-bind="args" v-model="value" /></div>',
  }),
} satisfies Meta<typeof TelephonyDestinationField>
export default meta
type Story = StoryObj<typeof meta>

const of = (type: DestinationChoice) => ({ ...destinationDraft(null, type), extensionId: '10', queueId: '8' })

export const Hangup: Story = { name: 'إنهاء المكالمة' }
export const Extension: Story = { name: 'تحويلة', args: { modelValue: of('extension') } }
export const Queue: Story = { name: 'قائمة انتظار', args: { modelValue: of('queue') } }
export const Announcement: Story = { name: 'رسالة صوتية', args: { modelValue: of('announcement') } }
export const External: Story = { name: 'رقم خارجي', args: { modelValue: of('external') } }
export const DidNumber: Story = { name: 'رقم وارد', args: { modelValue: of('none'), types: ['none', 'extension', 'queue'], label: 'التوجيه' } }
