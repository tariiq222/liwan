import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import TelephonyIvrEditor from '../../app/components/telephony/TelephonyIvrEditor.vue'
import { storyContext } from '../support/context'
import { ivrConfig, ivrHours, ivrLines, ivrPrompts } from './telephonyIvrFixtures'
const meta = {
 title: 'Settings/TelephonyIvrEditor', component: TelephonyIvrEditor,
 parameters: { layout: 'fullscreen', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/apps/telephony/ivr.vue:72', 'تحرير مسودة الرد الآلي وربط الأرقام ومحاكاة الدوام والعطلات والأرقام.') },
 args: { modelValue: ivrConfig, active: ivrConfig, lines: ivrLines, hours: ivrHours, prompts: ivrPrompts, extensions: [{ value: '9', label: '1009 · أحمد' }], queues: [{ value: '8', label: '6000 · المبيعات' }], disabled: false },
 render: args => ({ components: { TelephonyIvrEditor }, setup: () => ({ args, value: ref(JSON.parse(JSON.stringify(args.modelValue))) }), template: '<div dir="rtl" lang="ar" class="p-4"><TelephonyIvrEditor v-bind="args" v-model="value" /></div>' }),
} satisfies Meta<typeof TelephonyIvrEditor>
export default meta
type Story = StoryObj<typeof meta>
export const Draft: Story = { name: 'تحرير المسودة والمحاكاة' }
export const ReadOnly: Story = { name: 'تعطيل التعديل', args: { disabled: true } }
export const Empty: Story = { name: 'مسودة فارغة', args: { modelValue: { menus: [], bindings: [], closedPromptId: null }, lines: [] } }
