import type { Meta, StoryObj } from '@storybook/vue3-vite'
import CustodyTable from '../../../app/components/hr/expenses/CustodyTable.vue'
import ListCard from '@liwan/ui/app/components/shared/layout/ListCard.vue'
import PageContainer from '@liwan/ui/app/components/shared/layout/PageContainer.vue'
import { storyContext } from '../../support/context'
import { custodyFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/CustodyTable',
  component: CustodyTable,
  parameters: {
    layout: 'fullscreen',
    ...storyContext('apps/web/app/pages/hr/custody.vue:156', 'جدول العهد داخل بطاقة القائمة: الموظف والغرض والمبلغ والرصيد المتبقي وحالة العهدة.'),
  },
  args: {
    custodies: [
      custodyFixture(),
      custodyFixture({ id: 5, name: 'CUS/0005', state: 'draft', balance: 500, amount: 500, issued_at: null, employee: { id: 8, name: 'سارة القحطاني' } }),
      custodyFixture({ id: 6, name: 'CUS/0006', state: 'closed', balance: 0 }),
    ],
    rowTo: () => '/hr/custody/4',
    caption: 'العهد',
  },
  render: args => ({
    components: { CustodyTable, ListCard, PageContainer },
    setup: () => ({ args }),
    template: '<main class="liwan-shell-main"><PageContainer><ListCard><CustodyTable v-bind="args" /></ListCard></PageContainer></main>',
  }),
} satisfies Meta<typeof CustodyTable>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const Loading: Story = { name: 'أثناء التحميل', args: { loading: true } }
