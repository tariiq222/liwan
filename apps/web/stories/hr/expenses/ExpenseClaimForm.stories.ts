import type { Meta, StoryObj } from '@storybook/vue3-vite'
import ExpenseClaimForm from '../../../app/components/hr/expenses/ExpenseClaimForm.vue'
import CreatePanel from '@liwan/ui/app/components/shared/layout/CreatePanel.vue'
import { storyContext } from '../../support/context'
import { claimFixture, categoriesFixture, custodyFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/ExpenseClaimForm',
  component: ExpenseClaimForm,
  parameters: {
    layout: 'fullscreen',
    ...storyContext('apps/web/app/pages/hr/expenses/new.vue:33', 'نموذج المطالبة داخل `SharedCreatePanel`: التاريخ ومصدر الدفع وبنود المصروف مع إجماليها، وتذييل واحد `SharedFormActions`.'),
  },
  args: {
    categories: categoriesFixture.filter(category => category.active),
    custodies: [],
    currency: 'SAR',
    backTo: '/hr/expenses',
  },
  render: args => ({
    components: { ExpenseClaimForm, CreatePanel },
    setup: () => ({ args }),
    template: '<CreatePanel title="مطالبة جديدة" back-to="/hr/expenses"><ExpenseClaimForm v-bind="args" /></CreatePanel>',
  }),
} satisfies Meta<typeof ExpenseClaimForm>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const WithCustody: Story = { name: 'مع عهدة', args: { custodies: [custodyFixture()] } }
export const Editing: Story = { name: 'تعديل مسودة', args: { claim: claimFixture({ state: 'draft', allowed_actions: ['edit', 'submit', 'cancel'] }), custodies: [custodyFixture()] } }
