import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { FinanceScheduleSchema } from '@liwan/contracts'
import FinanceScheduleSummary from '../../app/components/finance/schedule/FinanceScheduleSummary.vue'
import { storyContext } from '../support/context'

const unscheduled = FinanceScheduleSchema.parse({
  auto_post: 'no',
  until: null,
  origin_id: null,
  author: null,
  held: null,
})

const monthly = FinanceScheduleSchema.parse({
  auto_post: 'monthly',
  until: '2027-06-30',
  origin_id: 14,
  author: { id: 7, name: 'سارة القحطاني' },
  held: null,
})

const heldLocked = FinanceScheduleSchema.parse({
  auto_post: 'monthly',
  until: '2027-06-30',
  origin_id: 14,
  author: { id: 7, name: 'سارة القحطاني' },
  held: { reason: 'period_locked' },
})

const meta = {
  title: 'Finance/FinanceScheduleSummary',
  component: FinanceScheduleSummary,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/components/finance/accounting/EntryRecordAside.vue:21', 'بطاقة ملخص الجدولة الدورية والتنبيه عند التعليق وإيقاف الجدولة بتأكيد مضمّن في الشريط الجانبي للقيود والفواتير.'),
  },
  args: {
    family: 'entries',
    recordId: 42,
    recordDate: '2026-12-31',
    schedule: monthly,
    scheduleTo: '/finance/accounting/entries/42/schedule',
    originTo: '/finance/accounting/entries/14',
    canSchedule: true,
    offersSchedule: true,
    scheduleBlockedReason: null,
    canUnschedule: true,
    offersUnschedule: true,
  },
} satisfies Meta<typeof FinanceScheduleSummary>
export default meta
type Story = StoryObj<typeof meta>

export const ScheduledMonthly: Story = { name: 'مجدول شهريًا' }
export const HeldPeriodLocked: Story = { name: 'معلّق بسبب قفل الفترة', args: { schedule: heldLocked } }
export const UnscheduledEditable: Story = {
  name: 'غير مجدول وقابل للجدولة',
  args: { schedule: unscheduled, originTo: null, canUnschedule: false, offersUnschedule: false },
}
export const BlockedByModule: Story = {
  name: 'محجوب بتعطيل القسم',
  args: { schedule: unscheduled, originTo: null, canSchedule: false, offersSchedule: true, scheduleBlockedReason: 'module_disabled', canUnschedule: false, offersUnschedule: false },
}
export const ReadOnlyViewer: Story = {
  name: 'عرض فقط',
  args: { schedule: monthly, canSchedule: false, offersSchedule: false, canUnschedule: false, offersUnschedule: false },
}
