import type { Meta, StoryObj } from '@storybook/vue3-vite'
import ExpenseCategoriesCard from '../../../app/components/hr/expenses/ExpenseCategoriesCard.vue'
import { storyContext } from '../../support/context'
import { categoriesFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/ExpenseCategoriesCard',
  component: ExpenseCategoriesCard,
  parameters: storyContext('apps/web/app/pages/settings/apps/hr/index.vue:256', 'إدارة فئات المصروفات: إعادة التسمية والإيصال والأرشفة والإضافة، ومع المالية حساب المصروف والحساب التحليلي.'),
  args: { categories: categoriesFixture, canEdit: true, accounts: null, analyticAccounts: null, reloadCategories: async () => undefined },
} satisfies Meta<typeof ExpenseCategoriesCard>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const WithAccounts: Story = {
  name: 'مع حسابات المالية',
  args: {
    categories: categoriesFixture.map(category => ({ ...category, finance: { account: category.id === 2 ? { id: 11, name: 'مصروفات المواصلات' } : null, analytic_account: null } })),
    accounts: [{ id: 11, code: '5101', name: 'مصروفات المواصلات' }, { id: 12, code: '5102', name: 'مصروفات الضيافة' }],
    analyticAccounts: [{ id: 3, name: 'المبيعات' }],
  },
}
export const ReadOnly: Story = { name: 'عرض فقط', args: { canEdit: false } }
