import type { Meta, StoryObj } from '@storybook/vue3-vite'
import TelephonyReportSchedulesCard from '../../app/components/telephony/TelephonyReportSchedulesCard.vue'
import { storyContext } from '../support/context'
import { reportSchedule, reportScheduleHandlers } from './reportScheduleHandlers'

const meta = {
  title: 'Telephony/ReportSchedules', component: TelephonyReportSchedulesCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/calls/reports.vue:62', 'قائمة جداول المشرف داخل تقارير الاتصالات، وصفوف جوال وروابط التعديل.') },
} satisfies Meta<typeof TelephonyReportSchedulesCard>
export default meta
type Story = StoryObj<typeof meta>
export const Scheduled: Story = { parameters: reportScheduleHandlers() }
export const PausedAndPartial: Story = { parameters: reportScheduleHandlers({ items: [{ ...reportSchedule, active: false, nextRunAt: null, lastStatus: 'partial' }] }) }
export const Empty: Story = { parameters: reportScheduleHandlers({ items: [] }) }
export const Loading: Story = { parameters: reportScheduleHandlers({ loading: true }) }
export const Failed: Story = { parameters: reportScheduleHandlers({ failure: true }) }
export const Forbidden: Story = { parameters: reportScheduleHandlers({ forbidden: true }) }
