import type { Meta, StoryObj } from '@storybook/vue3-vite'
import CustodyForm from '../../../app/components/hr/expenses/CustodyForm.vue'
import CreatePanel from '@liwan/ui/app/components/shared/layout/CreatePanel.vue'
import { storyContext } from '../../support/context'
import { custodyFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/CustodyForm',
  component: CustodyForm,
  parameters: {
    layout: 'fullscreen',
    ...storyContext('apps/web/app/pages/hr/custody/new.vue:25', 'نموذج العهدة داخل `SharedCreatePanel`: الموظف والمبلغ والغرض، وتذييل واحد `SharedFormActions`.'),
  },
  args: { currency: 'SAR', backTo: '/hr/custody' },
  render: args => ({
    components: { CustodyForm, CreatePanel },
    setup: () => ({ args }),
    template: '<CreatePanel title="عهدة جديدة" back-to="/hr/custody"><CustodyForm v-bind="args" /></CreatePanel>',
  }),
} satisfies Meta<typeof CustodyForm>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const Editing: Story = { name: 'تعديل مسودة', args: { custody: custodyFixture({ state: 'draft', issued_at: null, allowed_actions: ['edit', 'cancel'] }) } }
