import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinancePartnerCreditLimitSchema, type FinancePartnerCreditLimit } from '@liwan/contracts'
import PartnerCreditLimitForm from '../../app/components/finance/PartnerCreditLimitForm.vue'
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

const meta = {
  title: 'Finance/PartnerCreditLimitForm',
  component: PartnerCreditLimitForm,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/finance/partners/[partnerId]/credit-limit.vue:53', 'محرر حد الائتمان الكامل لجهة التعامل: اتباع الحد الافتراضي للشركة أو حد مخصص (صفر إعفاء من افتراضي موجب)، مع تعارض التعديل المرحلي وتحديث القيم.'),
  },
  render: args => ({
    components: { PartnerCreditLimitForm },
    setup() {
      return { args }
    },
    template: '<div class="max-w-3xl"><PartnerCreditLimitForm v-bind="args" /></div>',
  }),
} satisfies Meta<typeof PartnerCreditLimitForm>
export default meta
type Story = StoryObj<typeof meta>

function serve(record: FinancePartnerCreditLimit) {
  let current = record
  return {
    msw: {
      handlers: {
        partnerCreditLimitForm: [
          http.patch('/api/v1/finance/partners/:id/credit-limit', async ({ request }) => {
            const body = await request.json() as { use_partner_credit_limit: boolean; credit_limit?: number }
            current = FinancePartnerCreditLimitSchema.parse({
              ...current,
              use_partner_credit_limit: body.use_partner_credit_limit,
              credit_limit: body.use_partner_credit_limit ? body.credit_limit : current.account_default_credit_limit,
            })
            return HttpResponse.json(current)
          }),
          http.get('/api/v1/finance/partners/:id/credit-limit', () => HttpResponse.json(current)),
        ],
      },
    },
  }
}

const baseArgs = { backTo: '/finance/partners/1', reloadRecord: async () => followingDefault }

export const FollowingDefault: Story = {
  name: 'يتبع الحد الافتراضي للشركة',
  args: { ...baseArgs, record: followingDefault },
  parameters: serve(followingDefault),
}
export const CustomOverride: Story = {
  name: 'حد مخصص',
  args: { ...baseArgs, record: FinancePartnerCreditLimitSchema.parse({ ...followingDefault, use_partner_credit_limit: true, credit_limit: 12000 }) },
  parameters: serve(FinancePartnerCreditLimitSchema.parse({ ...followingDefault, use_partner_credit_limit: true, credit_limit: 12000 })),
}
export const ZeroExemption: Story = {
  name: 'إعفاء بصفر من حد افتراضي موجب',
  args: { ...baseArgs, record: FinancePartnerCreditLimitSchema.parse({ ...followingDefault, use_partner_credit_limit: true, credit_limit: 0 }) },
  parameters: serve(FinancePartnerCreditLimitSchema.parse({ ...followingDefault, use_partner_credit_limit: true, credit_limit: 0 })),
}
export const ReadOnly: Story = {
  name: 'عرض فقط',
  args: { ...baseArgs, record: FinancePartnerCreditLimitSchema.parse({ ...followingDefault, can_manage: false }) },
  parameters: serve(FinancePartnerCreditLimitSchema.parse({ ...followingDefault, can_manage: false })),
}
