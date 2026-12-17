import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { FinanceApprovalDetailSchema } from '@liwan/contracts'
import FinanceApprovalPanel from '../../app/components/finance/FinanceApprovalPanel.vue'
import { storyContext } from '../support/context'

const notSubmitted = FinanceApprovalDetailSchema.parse({
  required: true,
  status: 'not_submitted',
  frozen: false,
  request_id: null,
  revision: null,
  document_revision: 1,
  allowed_actions: ['submit'],
  blocked_actions: [],
  steps: null,
  events: null,
  cycle: null,
  process_revision: null,
})

const pendingReviewer = FinanceApprovalDetailSchema.parse({
  required: true,
  status: 'pending',
  frozen: true,
  request_id: 14,
  revision: 2,
  document_revision: 2,
  allowed_actions: ['approve', 'reject', 'withdraw'],
  blocked_actions: [],
  steps: [
    {
      sequence: 1,
      name: 'مراجعة المدير المالي',
      resolver: 'finance_reviewers',
      resolver_label: 'مراجعو المالية',
      reviewers: [{ id: 7, user_id: 7, name: 'سارة القحطاني' }],
      status: 'pending',
    },
  ],
  events: [
    {
      id: 101,
      kind: 'submitted',
      actor: { id: 4, user_id: 4, name: 'أحمد العتيبي' },
      comment: '',
      cycle: 1,
      created_at: '2026-12-16T08:30:00Z',
    },
  ],
  cycle: 1,
  process_revision: 1,
})

const approvedRelease = FinanceApprovalDetailSchema.parse({
  ...pendingReviewer,
  status: 'approved',
  allowed_actions: ['withdraw'],
  steps: [
    {
      ...pendingReviewer.steps![0]!,
      status: 'approved',
    },
  ],
  events: [
    ...pendingReviewer.events!,
    {
      id: 102,
      kind: 'approved',
      actor: { id: 7, user_id: 7, name: 'سارة القحطاني' },
      comment: 'تمت المراجعة والاعتماد.',
      cycle: 1,
      created_at: '2026-12-16T09:00:00Z',
    },
  ],
})

const segregationBlocked = FinanceApprovalDetailSchema.parse({
  ...pendingReviewer,
  allowed_actions: ['reject'],
  blocked_actions: [{ action: 'approve', reason: 'segregation_violation' }],
})

const meta = {
  title: 'Finance/FinanceApprovalPanel',
  component: FinanceApprovalPanel,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/components/finance/invoices/InvoiceRecordBody.vue:124', 'لوحة حالة الاعتماد والمراحل والإجراءات المضمّنة على سجلات الفواتير والقيود والمدفوعات.'),
  },
  args: {
    family: 'invoices',
    recordId: 12,
    approval: pendingReviewer,
  },
} satisfies Meta<typeof FinanceApprovalPanel>
export default meta
type Story = StoryObj<typeof meta>

export const NotSubmitted: Story = { name: 'بانتظار الإرسال', args: { approval: notSubmitted } }
export const PendingReview: Story = { name: 'قيد المراجعة ومجمّد', args: { approval: pendingReviewer } }
export const ApprovedFrozen: Story = { name: 'معتمد مع إمكانية سحب الاعتماد', args: { approval: approvedRelease } }
export const SegregationBlocked: Story = { name: 'محجوب بفصل المهام', args: { approval: segregationBlocked } }
