import type { Meta, StoryObj } from '@storybook/vue3-vite'
import RelationshipWarning from '../../../app/components/hr/payroll/RelationshipWarning.vue'
import { storyContext } from '../../support/context'

// The non-blocking notice shown for a relationship other than employee; for an employee it renders nothing.
const meta = {
  title: 'HR/Payroll/RelationshipWarning',
  component: RelationshipWarning,
  parameters: {
    ...storyContext('apps/web/app/components/hr/payroll/CompensationSection.vue:45', 'تنبيه غير مانع يظهر حين يختار العميل نوع علاقة غير «موظف»: النص يبيّن هل تُحتسب التأمينات ونهاية الخدمة للشخص بحسب المفتاح، وحماية الأجور تبقى، ولا يمنع المسير ولا الصرف.'),
  },
  args: { relationship: 'independent_contractor', statutoryBenefits: false },
} satisfies Meta<typeof RelationshipWarning>

export default meta
type Story = StoryObj<typeof meta>

export const Contractor: Story = { name: 'متعاقد مستقل بلا تأمينات' }

export const ContractorWithBenefits: Story = { name: 'متعاقد مستقل بتأمينات مفعّلة', args: { statutoryBenefits: true } }

export const Employee: Story = { name: 'موظف (لا تنبيه)', args: { relationship: 'employee', statutoryBenefits: true } }
