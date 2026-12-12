import type { Meta, StoryObj } from '@storybook/vue3-vite'
import TelephonyReportScheduleForm from '../../app/components/telephony/TelephonyReportScheduleForm.vue'
import { storyContext } from '../support/context'
import { reportSchedule, reportScheduleHandlers } from './reportScheduleHandlers'

const meta = {
  title: 'Telephony/ReportScheduleForm', component: TelephonyReportScheduleForm,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/calls/report-schedules/new.vue:14', 'جدولة تقارير للمستخدمين المصرح لهم داخل الشركة، دون عناوين بريد حرة.') },
  args: { backTo: '/calls/reports#schedules' },
  render: args => ({ components: { TelephonyReportScheduleForm }, setup: () => ({ args }), template: '<TelephonyReportScheduleForm v-bind="args" />' }),
} satisfies Meta<typeof TelephonyReportScheduleForm>
export default meta
type Story = StoryObj<typeof meta>
export const Create: Story = { parameters: reportScheduleHandlers() }
export const Edit: Story = { args: { schedule: reportSchedule }, parameters: reportScheduleHandlers() }
export const Paused: Story = { args: { schedule: { ...reportSchedule, active: false, nextRunAt: null } }, parameters: reportScheduleHandlers() }
export const RecipientReadFailed: Story = { parameters: reportScheduleHandlers({ recipientFailure: true }) }
