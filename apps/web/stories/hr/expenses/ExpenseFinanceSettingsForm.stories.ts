import type { Meta, StoryObj } from '@storybook/vue3-vite'
import ExpenseFinanceSettingsForm from '../../../app/components/hr/expenses/ExpenseFinanceSettingsForm.vue'
import { storyContext } from '../../support/context'

const meta = {
  title: 'HR/Expenses/ExpenseFinanceSettingsForm',
  component: ExpenseFinanceSettingsForm,
  parameters: storyContext('apps/web/app/pages/settings/apps/hr/index.vue:266', 'محاسبة المصروفات: دفتر القيود وحساب مستحقات الموظفين وحساب العهد؛ تظهر عند وجود جسر المالية فقط.'),
  args: {
    settings: { journal: { id: 1, name: 'قيود عامة' }, employee_payable_account: null, custody_account: null },
    canEdit: true,
    journals: [{ id: 1, name: 'قيود عامة' }, { id: 2, name: 'قيود المصروفات' }],
    accounts: [{ id: 21, code: '2105', name: 'مستحقات الموظفين' }, { id: 22, code: '1150', name: 'عهد الموظفين' }],
    reloadSettings: async () => ({ journal: { id: 1, name: 'قيود عامة' }, employee_payable_account: null, custody_account: null }),
  },
} satisfies Meta<typeof ExpenseFinanceSettingsForm>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const ReadOnly: Story = { name: 'عرض فقط بلا صلاحية المالية', args: { canEdit: false, journals: null, accounts: null } }
