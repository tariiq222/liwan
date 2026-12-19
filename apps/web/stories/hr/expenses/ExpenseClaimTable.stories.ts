import type { Meta, StoryObj } from '@storybook/vue3-vite'
import ExpenseClaimTable from '../../../app/components/hr/expenses/ExpenseClaimTable.vue'
import ListCard from '@liwan/ui/app/components/shared/layout/ListCard.vue'
import PageContainer from '@liwan/ui/app/components/shared/layout/PageContainer.vue'
import { storyContext } from '../../support/context'
import { claimSummaryFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/ExpenseClaimTable',
  component: ExpenseClaimTable,
  parameters: {
    layout: 'fullscreen',
    ...storyContext('apps/web/app/pages/hr/expenses.vue:164', 'جدول المطالبات داخل بطاقة القائمة: المطالبة والموظف والتاريخ ومصدر الدفع والإجمالي وحالة المطالبة.'),
  },
  args: {
    claims: [
      claimSummaryFixture(),
      claimSummaryFixture({ id: 6, name: 'EXP/0006', state: 'approved', employee: { id: 8, name: 'سارة القحطاني' } }),
      claimSummaryFixture({ id: 7, name: 'EXP/0007', state: 'draft', approval_mode: null, submitted_at: null }),
      claimSummaryFixture({ id: 8, name: 'EXP/0008', state: 'posted', funding: 'custody', custody: { id: 4, name: 'CUS/0004' } }),
      claimSummaryFixture({ id: 9, name: 'EXP/0009', state: 'refused' }),
    ],
    rowTo: () => '/hr/expenses/5',
    caption: 'المطالبات',
  },
  render: args => ({
    components: { ExpenseClaimTable, ListCard, PageContainer },
    setup: () => ({ args }),
    template: '<main class="liwan-shell-main"><PageContainer><ListCard><ExpenseClaimTable v-bind="args" /></ListCard></PageContainer></main>',
  }),
} satisfies Meta<typeof ExpenseClaimTable>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const Loading: Story = { name: 'أثناء التحميل', args: { loading: true } }
