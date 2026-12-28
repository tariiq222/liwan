import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { useI18n } from 'vue-i18n'
import EnrollmentForm from '../../../app/components/hr/insurance/EnrollmentForm.vue'
import ActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import { storyContext } from '../../support/context'
import { planFixture } from './fixtures'

// The enrollment create form inside the /hr/insurance/enrollments/new SharedActionModal.
const meta = {
  title: 'HR/Insurance/EnrollmentForm',
  component: EnrollmentForm,
  parameters: {
    layout: 'fullscreen',
    ...storyContext('apps/web/app/pages/hr/insurance/enrollments/new.vue:26', 'نموذج تسجيل موظف في خطة تأمين داخل `SharedActionModal`: الموظف والخطة وتواريخ التغطية ورقم العضوية والحصص الشهرية، وتذييل واحد `SharedFormActions`.'),
  },
  args: {
    plans: [planFixture(), planFixture({ id: 4, name: 'الباقة الفضية 2026', tier: 'فضية' })],
    backTo: '/hr/insurance',
  },
  render: args => ({
    components: { EnrollmentForm, ActionModal },
    setup: () => ({ args, t: useI18n().t }),
    template: '<ActionModal :title="t(\'hrInsurance.newEnrollment\')" back-to="/hr/insurance"><EnrollmentForm v-bind="args" /></ActionModal>',
  }),
} satisfies Meta<typeof EnrollmentForm>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'نموذج التسجيل' }
export const NoPlans: Story = { name: 'بلا خطة سارية', args: { plans: [] } }
