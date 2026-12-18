import type { Meta, StoryObj } from '@storybook/vue3-vite'
import ExpenseApprovalCard from '../../../app/components/hr/expenses/ExpenseApprovalCard.vue'
import { storyContext } from '../../support/context'
import { approvalFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/ExpenseApprovalCard',
  component: ExpenseApprovalCard,
  parameters: storyContext('apps/web/app/pages/hr/expenses/[claimId].vue:201', 'بطاقة الاعتماد: طريقة اعتماد المطالبة، ومراحل مسار الاعتماد بمراجعيها وحالة كل مرحلة.'),
  args: { approval: approvalFixture() },
} satisfies Meta<typeof ExpenseApprovalCard>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const Reviewer: Story = { name: 'مراجع في المسار', args: { approval: approvalFixture({ can_review: true }) } }
export const Manager: Story = { name: 'المدير المباشر', args: { approval: approvalFixture({ mode: 'manager', request_id: null, state: null, steps: [] }) } }
export const Auto: Story = { name: 'اعتماد تلقائي', args: { approval: approvalFixture({ mode: 'auto', request_id: null, state: null, steps: [] }) } }
