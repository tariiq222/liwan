import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import TelephonyIvrDiagram from '../../app/components/telephony/TelephonyIvrDiagram.vue'
import { ivrGraph } from '../../app/composables/telephony/ivrRouting'
import { storyContext } from '../support/context'
import { ivrConfig, ivrHours, ivrLines } from './telephonyIvrFixtures'
const meta = {
 title: 'Settings/TelephonyIvrDiagram', component: TelephonyIvrDiagram,
 parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/telephony/TelephonyIvrEditor.vue:104', 'مخطط تفاعلي لكل فروع المكالمة مع التكبير والتحريك ومسار المحاكاة.') },
 args: { graph: ivrGraph(ivrConfig, ivrLines, ivrHours), selected: 'menu:main', highlight: ['menu:main', 'option:main:1'], destinationLabels: { 'option:main:1': 'طابور المبيعات', 'option:main:2': '1009', 'fallback:main': 'إنهاء المكالمة' } },
 render: args => ({ components: { TelephonyIvrDiagram }, setup: () => ({ args, selected: ref(args.selected) }), template: '<div dir="rtl" lang="ar"><TelephonyIvrDiagram v-bind="args" :selected="selected" @select="selected = $event" /></div>' }),
} satisfies Meta<typeof TelephonyIvrDiagram>
export default meta
type Story = StoryObj<typeof meta>
export const AllBranches: Story = { name: 'جميع الفروع ومسار المحاكاة' }
