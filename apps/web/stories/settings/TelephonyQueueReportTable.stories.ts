import type { Meta, StoryObj } from '@storybook/vue3-vite'
import TelephonyQueueReportTable from '../../app/components/telephony/TelephonyQueueReportTable.vue'
import { storyContext } from '../support/context'

const metrics = { total: 10, answered: 7, abandoned: 2, other: 1, waitSeconds: 150, waitCount: 10, averageWaitSeconds: 15, talkSeconds: 420, talkCount: 7, averageTalkSeconds: 60, handleSeconds: 490, averageHandleSeconds: 70, recordingsAvailable: 5 }
const meta = {
  title: 'Telephony/QueueReportTable', component: TelephonyQueueReportTable,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/calls/reports.vue:93', 'أرقام قوائم الانتظار المجمعة بدون بيانات المتصلين أو روابط التسجيل.') },
  args: { title: 'حسب قائمة الانتظار', rows: [{ key: '1', name: 'خدمة العملاء', ...metrics }] },
  render: args => ({ components: { TelephonyQueueReportTable }, setup: () => ({ args }), template: '<TelephonyQueueReportTable v-bind="args" />' }),
} satisfies Meta<typeof TelephonyQueueReportTable>
export default meta
type Story = StoryObj<typeof meta>
export const Queues: Story = { name: 'أداء الخدمة' }
export const Empty: Story = { name: 'لا مكالمات', args: { rows: [] } }
export const RecordingDenied: Story = { name: 'بدون صلاحية التسجيلات', args: { rows: [{ key: '1', name: 'خدمة العملاء', ...metrics, recordingsAvailable: null }] } }
