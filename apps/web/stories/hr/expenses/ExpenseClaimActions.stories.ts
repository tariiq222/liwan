import type { Meta, StoryObj } from '@storybook/vue3-vite'
import ExpenseClaimActions from '../../../app/components/hr/expenses/ExpenseClaimActions.vue'
import { storyContext } from '../../support/context'
import { claimFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/ExpenseClaimActions',
  component: ExpenseClaimActions,
  parameters: storyContext('apps/web/app/pages/hr/expenses/[claimId].vue:144', 'أزرار المطالبة بحسب `allowed_actions` وتأكيد مضمّن لكل خطوة؛ الرفض يطلب سببًا.'),
  args: { claim: claimFixture({ allowed_actions: ['approve', 'refuse'] }), editTo: '/hr/expenses/5?edit=1', pending: null },
} satisfies Meta<typeof ExpenseClaimActions>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const Draft: Story = { name: 'مسودة المقدّم', args: { claim: claimFixture({ state: 'draft', allowed_actions: ['edit', 'submit', 'cancel'] }) } }
export const Submitted: Story = { name: 'مقدّمة (سحب)', args: { claim: claimFixture({ allowed_actions: ['withdraw'] }) } }
export const Approved: Story = { name: 'معتمدة مع المالية', args: { claim: claimFixture({ state: 'approved', allowed_actions: ['post'] }) } }
export const Posted: Story = { name: 'مرحّلة (تسجيل الدفع)', args: { claim: claimFixture({ state: 'posted', allowed_actions: ['pay'] }) } }
export const Pending: Story = { name: 'أثناء الإرسال', args: { pending: 'approve' } }
