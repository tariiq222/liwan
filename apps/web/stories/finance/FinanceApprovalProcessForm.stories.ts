import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { FinanceApprovalProcessEditorSchema } from '@liwan/contracts'
import FinanceApprovalProcessForm from '../../app/components/finance/settings/FinanceApprovalProcessForm.vue'
import { storyContext } from '../support/context'

const process = FinanceApprovalProcessEditorSchema.parse({
  id: 2,
  name: 'اعتماد فواتير العملاء',
  description: 'مراجعة فواتير المبيعات قبل الترحيل.',
  purpose: 'work',
  stage_approval_mode: 'per_stage',
  state: 'published',
  revision: 3,
  execution_kind: 'finance_customer_invoice',
  steps: [
    {
      name: 'مراجعو المالية',
      reviewer_ids: [],
      reviewers: [],
      ineligible_reviewer_ids: [],
      resolver: 'finance_reviewers',
      resolver_label: 'مراجعو المالية',
    },
  ],
})

const meta = {
  title: 'Finance/FinanceApprovalProcessForm',
  component: FinanceApprovalProcessForm,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/apps/finance/approvals/[kind]/edit.vue:86', 'محرّر مراحل عملية الاعتماد المالية الخاصة بكل نوع مستند.'),
  },
  args: {
    process,
    kind: 'customer_invoice',
    resolvers: [{ key: 'finance_reviewers', label: 'مراجعو المالية' }],
    backTo: '/settings/apps/finance?tab=compliance#approvals',
    save: async () => process,
    refresh: async () => process,
  },
} satisfies Meta<typeof FinanceApprovalProcessForm>
export default meta
type Story = StoryObj<typeof meta>

export const DefaultResolverStage: Story = { name: 'مرحلة بقاعدة مراجعي المالية' }
export const NamedReviewersStage: Story = {
  name: 'مرحلة بمراجعين محددين',
  args: {
    process: {
      ...process,
      steps: [
        {
          name: 'المدير المالي',
          reviewer_ids: [7],
          reviewers: [{ id: 7, user_id: 7, name: 'سارة القحطاني' }],
          ineligible_reviewer_ids: [],
          resolver: null,
          resolver_label: null,
        },
      ],
    },
  },
}
