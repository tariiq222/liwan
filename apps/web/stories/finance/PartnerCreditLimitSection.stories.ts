import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinancePartnerCreditLimitSchema, type FinancePartnerCreditLimit } from '@liwan/contracts'
import PartnerCreditLimitSection from '../../app/components/finance/PartnerCreditLimitSection.vue'
import { storyContext } from '../support/context'

const followingDefault = FinancePartnerCreditLimitSchema.parse({
  partner_id: 1,
  currency: 'SAR',
  credit_limit: 7500,
  use_partner_credit_limit: false,
  account_default_credit_limit: 7500,
  open_cheque_amount: 0,
  can_manage: true,
})

const custom = FinancePartnerCreditLimitSchema.parse({
  ...followingDefault,
  credit_limit: 12000,
  use_partner_credit_limit: true,
})

const readOnly = FinancePartnerCreditLimitSchema.parse({ ...custom, can_manage: false })

const meta = {
  title: 'Finance/PartnerCreditLimitSection',
  component: PartnerCreditLimitSection,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/finance/partners/[partnerId].vue:88', 'قسم حد الائتمان في صفحة جهة التعامل: القيمة المعتمدة ونوعها والحد الافتراضي للشركة ورابط التعديل الكامل لمن يملك الإدارة.'),
  },
  args: {
    partnerId: 1,
    partnerName: 'شركة النخبة للتجارة',
    editTo: '/finance/partners/1/credit-limit',
  },
} satisfies Meta<typeof PartnerCreditLimitSection>
export default meta
type Story = StoryObj<typeof meta>

function serve(record: FinancePartnerCreditLimit) {
  return {
    msw: {
      handlers: {
        partnerCreditLimit: [
          http.get('/api/v1/finance/partners/:id/credit-limit', () => HttpResponse.json(record)),
        ],
      },
    },
  }
}

export const FollowingDefault: Story = {
  name: 'يتبع الحد الافتراضي',
  parameters: serve(followingDefault),
}
export const CustomLimit: Story = {
  name: 'حد مخصص مع رابط التعديل',
  parameters: serve(custom),
}
export const ReadOnly: Story = {
  name: 'عرض فقط بلا رابط تعديل',
  parameters: serve(readOnly),
}
export const WithUncollectedCheques: Story = {
  name: 'شيكات غير محصّلة ضمن الانكشاف',
  parameters: serve(FinancePartnerCreditLimitSchema.parse({ ...custom, open_cheque_amount: 2500 })),
}
