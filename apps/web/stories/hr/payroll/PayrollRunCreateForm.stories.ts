import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { useI18n } from 'vue-i18n'
import PayrollRunCreateForm from '../../../app/components/hr/payroll/PayrollRunCreateForm.vue'
import ActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import { storyContext } from '../../support/context'

// The payroll run create form inside the /hr/payroll/new SharedActionModal: it asks for the month only, posts it and
// reports the created run; the page owns the navigation.
const meta = {
  title: 'HR/Payroll/PayrollRunCreateForm',
  component: PayrollRunCreateForm,
  parameters: {
    layout: 'fullscreen',
    ...storyContext('apps/web/app/pages/hr/payroll/new.vue:23', 'نموذج إنشاء المسير داخل `SharedActionModal`: `SharedFormSection panel` بحقل الشهر، وتذييل واحد `SharedFormActions`.'),
  },
  args: { backTo: '/hr/payroll' },
  render: args => ({
    components: { PayrollRunCreateForm, ActionModal },
    setup: () => ({ args, t: useI18n().t }),
    template: '<ActionModal size="md" :title="t(\'hrPayroll.runs.new\')" back-to="/hr/payroll"><PayrollRunCreateForm v-bind="args" /></ActionModal>',
  }),
} satisfies Meta<typeof PayrollRunCreateForm>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'نموذج المسير' }
