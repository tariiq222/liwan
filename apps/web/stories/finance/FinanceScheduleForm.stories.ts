import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { FinanceScheduleSchema } from '@liwan/contracts'
import FinanceScheduleForm from '../../app/components/finance/schedule/FinanceScheduleForm.vue'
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

const meta = {
  title: 'Finance/FinanceScheduleForm',
  component: FinanceScheduleForm,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/finance/accounting/entries/[id]/schedule.vue:32', 'نموذج جدولة الترحيل والتكرار لمسودة قيد أو فاتورة عميل أو فاتورة مورد في صفحة الجدولة المخصّصة.'),
  },
  args: {
    family: 'entries',
    recordId: 42,
    recordDate: '2026-12-31',
    schedule: unscheduled,
    backTo: '/finance/accounting/entries/42',
  },
} satisfies Meta<typeof FinanceScheduleForm>
export default meta
type Story = StoryObj<typeof meta>

export const NewSchedule: Story = { name: 'جدولة جديدة' }
export const EditMonthly: Story = { name: 'تعديل جدولة شهرية بتاريخ انتهاء', args: { schedule: monthly } }
