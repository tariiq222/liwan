import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import TelephonyBusinessHoursFields from '../../app/components/telephony/TelephonyBusinessHoursFields.vue'
import { businessHoursDraft } from '../../app/composables/telephony/businessHoursDraft'
import { storyContext } from '../support/context'

const meta = {
  title: 'Settings/TelephonyBusinessHoursFields',
  component: TelephonyBusinessHoursFields,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/telephony/TelephonyBusinessHoursSettingsCard.vue:67', 'ساعات العمل: فترات أسبوعية واستثناءات التواريخ ووجهة الإغلاق.') },
  args: {
    modelValue: businessHoursDraft({
      timezone: 'Asia/Riyadh',
      weekly: [{ day: 0, startMinute: 540, endMinute: 720 }, { day: 0, startMinute: 840, endMinute: 1020 }],
      exceptions: [{ date: '2026-12-25', windows: [] }, { date: '2026-12-31', windows: [{ startMinute: 540, endMinute: 780 }] }],
      closedDestination: { type: 'announcement', announcement: 'closed', extension: null, queue: null, number: null },
    }),
    extensions: [{ value: '10', label: '1001 · أحمد السالم' }],
    queues: [{ value: '8', label: '6000 · خدمة العملاء' }],
    queuesEnabled: true,
  },
  render: args => ({
    components: { TelephonyBusinessHoursFields },
    setup: () => ({ args, value: ref(JSON.parse(JSON.stringify(args.modelValue))) }),
    template: '<div dir="rtl" lang="ar" class="max-w-3xl"><TelephonyBusinessHoursFields v-bind="args" v-model="value" /></div>',
  }),
} satisfies Meta<typeof TelephonyBusinessHoursFields>
export default meta
type Story = StoryObj<typeof meta>

export const SplitWindowsAndClosedDate: Story = { name: 'فترات متعددة وتاريخ مغلق' }
export const ReadOnly: Story = { name: 'للقراءة فقط', args: { disabled: true } }
