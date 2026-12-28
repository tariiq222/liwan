import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { useI18n } from 'vue-i18n'
import CustodyForm from '../../../app/components/hr/expenses/CustodyForm.vue'
import ActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import { storyContext } from '../../support/context'
import { custodyFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/CustodyForm',
  component: CustodyForm,
  parameters: {
    layout: 'fullscreen',
    ...storyContext('apps/web/app/pages/hr/custody/new.vue:25', 'نموذج العهدة داخل `SharedActionModal`: الموظف والمبلغ والغرض، وتذييل واحد `SharedFormActions`.'),
  },
  args: { currency: 'SAR', backTo: '/hr/custody' },
  render: args => ({
    components: { CustodyForm, ActionModal },
    setup: () => ({ args, t: useI18n().t }),
    template: '<ActionModal size="md" :title="t(\'hrExpenses.custody.new\')" back-to="/hr/custody"><CustodyForm v-bind="args" /></ActionModal>',
  }),
} satisfies Meta<typeof CustodyForm>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const Editing: Story = { name: 'تعديل مسودة', args: { custody: custodyFixture({ state: 'draft', issued_at: null, allowed_actions: ['edit', 'cancel'] }) } }
