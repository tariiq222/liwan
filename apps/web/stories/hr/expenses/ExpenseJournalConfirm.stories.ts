import type { Meta, StoryObj } from '@storybook/vue3-vite'
import ExpenseJournalConfirm from '../../../app/components/hr/expenses/ExpenseJournalConfirm.vue'
import { storyContext } from '../../support/context'
import { journalsFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/ExpenseJournalConfirm',
  component: ExpenseJournalConfirm,
  parameters: storyContext('apps/web/app/pages/hr/expenses/[claimId].vue:164', 'تأكيد مضمّن لخطوة تحرّك المال: الدفتر والتاريخ، وفي رد العهدة المبلغ وملاحظة.'),
  args: {
    title: 'تسجيل دفع المطالبة',
    description: 'اختر دفتر البنك أو الصندوق الذي يُدفع منه للموظف، وتاريخ الدفع.',
    confirmLabel: 'تسجيل الدفع',
    journals: journalsFixture,
    pending: false,
    error: null,
    defaultDate: '2026-12-10',
    currency: 'SAR',
  },
} satisfies Meta<typeof ExpenseJournalConfirm>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const Returning: Story = { name: 'رد مبلغ من العهدة', args: { returning: true, title: 'تسجيل رد مبلغ', confirmLabel: 'تسجيل الرد' } }
export const NoJournals: Story = { name: 'بلا دفاتر متاحة', args: { journals: [] } }
export const Pending: Story = { name: 'أثناء الإرسال', args: { pending: true } }
