import type { Meta, StoryObj } from '@storybook/vue3-vite'
import HelpdeskRequestTypesSection from '../../app/components/helpdesk/settings/HelpdeskRequestTypesSection.vue'
import { storyContext } from '../support/context'
import { requestTypeRows } from './helpdeskFixtures'

const meta = {
  title: 'Helpdesk/HelpdeskRequestTypesSection',
  component: HelpdeskRequestTypesSection,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/settings/apps/helpdesk/index.vue:104', 'أنواع الطلبات الخمسة التي يرسلها منتج بمفتاح تكامل: فريق كل نوع ونص الخطوة التالية بالعربية والإنجليزية، ورابط إلى صفحة تعديل كل نوع. الأنواع ثابتة فلا إضافة ولا حذف.'),
  },
  args: { rows: requestTypeRows, canEdit: true },
} satisfies Meta<typeof HelpdeskRequestTypesSection>
export default meta
type Story = StoryObj<typeof meta>

export const RequestTypes: Story = { name: 'أنواع الطلبات' }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canEdit: false } }
