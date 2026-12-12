import type { Meta, StoryObj } from '@storybook/vue3-vite'
import TelephonyIvrReview from '../../app/components/telephony/TelephonyIvrReview.vue'
import { ivrNestedConfig, ivrPrompts } from './telephonyIvrFixtures'
import { storyContext } from '../support/context'
const meta = {
  title: 'Settings/TelephonyIvrReview', component: TelephonyIvrReview,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/components/telephony/TelephonyIvrWorkspace.vue:109', 'مراجعة الأرقام والخيارات والتسجيلات والوجهة الاحتياطية قبل التفعيل.') },
  args: { config: ivrNestedConfig, prompts: ivrPrompts, extensions: [{ value: '9', label: '1009 · أحمد السالم' }], queues: [{ value: '8', label: '6000 · خدمة العملاء' }] },
  render: args => ({ components: { TelephonyIvrReview }, setup: () => ({ args }), template: '<div class="max-w-xl"><TelephonyIvrReview v-bind="args" /></div>' }),
} satisfies Meta<typeof TelephonyIvrReview>
export default meta
type Story = StoryObj<typeof meta>
export const FiveLevels: Story = { name: 'مراجعة المسارات المتفرّعة' }
