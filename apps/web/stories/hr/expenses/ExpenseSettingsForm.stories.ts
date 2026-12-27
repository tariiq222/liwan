import type { Meta, StoryObj } from '@storybook/vue3-vite'
import ExpenseSettingsForm from '../../../app/components/hr/expenses/ExpenseSettingsForm.vue'
import { storyContext } from '../../support/context'
import { settingsFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/ExpenseSettingsForm',
  component: ExpenseSettingsForm,
  parameters: storyContext('apps/web/app/pages/settings/apps/hr/index.vue:304', 'سياسة المصروفات للشركة: طريقة الاعتماد وحده، والإيصالات، والعهد وحدها لكل موظف.'),
  args: { settings: settingsFixture, canEdit: true, processes: [{ id: 21, name: 'اعتماد المصروفات' }], reloadSettings: async () => ({ ...settingsFixture, revision: 3 }) },
} satisfies Meta<typeof ExpenseSettingsForm>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const ProcessMode: Story = { name: 'مسار اعتماد', args: { settings: { ...settingsFixture, claim_approval: 'process', process: { id: 21, name: 'اعتماد المصروفات' } } } }
export const Minimal: Story = { name: 'بلا اعتماد ولا عهد', args: { settings: { ...settingsFixture, claim_approval: 'off', claim_threshold: null, receipt_required: 'off', custody: 'off', custody_limit_per_employee: null } } }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canEdit: false } }
