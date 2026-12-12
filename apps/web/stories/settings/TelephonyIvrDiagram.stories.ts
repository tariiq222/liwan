import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import TelephonyIvrDiagram from '../../app/components/telephony/TelephonyIvrDiagram.vue'
import { ivrGraph } from '../../app/composables/telephony/ivrRouting'
import { storyContext } from '../support/context'
import { ivrNestedConfig, ivrConfig, ivrHours, ivrLines } from './telephonyIvrFixtures'
const meta = {
 title: 'Settings/TelephonyIvrDiagram', component: TelephonyIvrDiagram,
 parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/telephony/TelephonyIvrEditor.vue:180', 'مخطط تفاعلي لكل فروع المكالمة مع التكبير والتحريك ومسار المحاكاة.') },
 args: { graph: ivrGraph(ivrConfig, ivrLines, ivrHours), selected: 'menu:main', highlight: ['menu:main', 'option:main:1'], destinationLabels: { 'option:main:1': 'طابور المبيعات', 'option:main:2': '1009', 'fallback:main': 'إنهاء المكالمة' } },
 render: args => ({ components: { TelephonyIvrDiagram }, setup: () => ({ args, selected: ref(args.selected) }), template: '<div dir="rtl" lang="ar"><TelephonyIvrDiagram v-bind="args" :selected="selected" @select="selected = $event" /></div>' }),
} satisfies Meta<typeof TelephonyIvrDiagram>
export default meta
type Story = StoryObj<typeof meta>
export const AllBranches: Story = { name: 'جميع الفروع ومسار المحاكاة' }
export const FiveLevels: Story = { name: 'نظرة عامة على خمس قوائم', args: { graph: ivrGraph(ivrNestedConfig, ivrLines, ivrHours), highlight: ['menu:main', 'option:main:1', 'menu:sales', 'option:sales:1', 'menu:existing', 'option:existing:1', 'menu:tracking', 'option:tracking:1', 'menu:accounts', 'option:accounts:1'], destinationLabels: { 'option:main:1': 'المبيعات وخدمة العملاء', 'option:main:2': 'الفواتير والحسابات', 'option:sales:1': 'متابعة طلب قائم', 'option:sales:2': 'الفواتير والحسابات', 'option:existing:1': 'متابعة حالة الطلب والتوصيل', 'option:tracking:1': 'الفواتير والحسابات', 'option:accounts:1': 'طابور المبيعات', 'option:accounts:2': '1009' } } }
