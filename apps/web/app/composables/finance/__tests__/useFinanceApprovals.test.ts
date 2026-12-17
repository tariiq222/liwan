import { createSSRApp, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  FinanceApprovalProcessBindingSchema,
  FinanceApprovalProcessEditorSchema,
  FinanceInvoiceDetailSchema,
  FinancePaymentDetailSchema,
  JournalEntryDetailSchema,
} from '@liwan/contracts'
import {
  useCreateDefaultFinanceApprovalProcess,
  useFinanceDocumentApprovalAction,
  useSaveFinanceApprovalProcessEditor,
} from '../useFinanceApprovals'
import { financeChequeKeys } from '../useFinanceCheques'
import { financeEntryKeys } from '../useFinanceEntries'
import { financeInvoiceKeys } from '../useFinanceInvoices'
import { financePaymentKeys, useFinancePaymentPost } from '../useFinancePayments'

const approvalDetail = {
  required: true,
  status: 'pending' as const,
  frozen: true,
  request_id: 11,
  revision: 2,
  document_revision: 3,
  allowed_actions: ['approve', 'reject', 'withdraw'] as const,
  blocked_actions: [],
  steps: null,
  events: null,
  cycle: 1,
  process_revision: 1,
}

const invoiceDetail = FinanceInvoiceDetailSchema.parse({
  id: 5,
  name: null,
  move_type: 'out_invoice',
  state: 'draft',
  payment_state: 'not_paid',
  partner: { id: 1, name: 'شركة الأفق' },
  journal: { id: 1, name: 'المبيعات' },
  date: '2026-12-16',
  invoice_date: '2026-12-16',
  invoice_date_due: '2026-12-30',
  payment_term: null,
  currency: 'SAR',
  amount_untaxed: 1000,
  amount_tax: 150,
  amount_total: 1150,
  amount_residual: 1150,
  zatca_environment: null,
  ref: '',
  debit_origin: null,
  credit_origin: null,
  zatca: null,
  lines: [],
  approval: approvalDetail,
  allowed_actions: [],
  blocked_actions: [{ action: 'post', reason: 'approval_required' }],
})

const paymentDetail = FinancePaymentDetailSchema.parse({
  id: 9,
  name: null,
  payment_type: 'outbound',
  is_cheque: false,
  partner_type: 'supplier',
  state: 'draft',
  partner: { id: 2, name: 'مورد' },
  journal: { id: 3, name: 'البنك' },
  date: '2026-12-16',
  memo: '',
  currency: 'SAR',
  amount: 500,
  unallocated: 0,
  exchange_difference: 0,
  invoices: [],
  intended_allocations: [{ invoice: { id: 4, name: 'BILL/2026/0004' }, amount: 500, currency: 'SAR' }],
  paired_payment: null,
  approval: approvalDetail,
  allowed_actions: [],
  blocked_actions: [{ action: 'post', reason: 'approval_required' }],
})

const entryDetail = JournalEntryDetailSchema.parse({
  id: 7,
  name: null,
  state: 'draft',
  date: '2026-12-16',
  ref: 'قيد',
  journal: { id: 5, name: 'عام' },
  currency: 'SAR',
  amount_total: 1000,
  lines: [],
  approval: approvalDetail,
  allowed_actions: [],
  blocked_actions: [{ action: 'post', reason: 'approval_required' }],
})

function stubSession(api: ReturnType<typeof vi.fn>) {
  const me = ref({ id: 7, company: { id: 3 } })
  vi.stubGlobal('useApi', () => ({ $api: api }))
  vi.stubGlobal('useMe', () => ({ me }))
  vi.stubGlobal('useNuxtApp', () => ({ $financeIdentityGeneration: ref(0) }))
}

describe('useFinanceApprovals', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('submits an invoice for approval and updates the invoice detail cache', async () => {
    const api = vi.fn().mockResolvedValue(invoiceDetail)
    stubSession(api)
    const client = new QueryClient()
    const app = createSSRApp({
      async setup() {
        await useFinanceDocumentApprovalAction('invoices').mutateAsync({
          id: 5,
          action: 'submit',
          body: { document_revision: 2 },
        })
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(api).toHaveBeenCalledWith('/api/v1/finance/invoices/5/approval/submit', {
      method: 'POST',
      body: { document_revision: 2 },
      schema: FinanceInvoiceDetailSchema,
    })
    expect(client.getQueryData(financeInvoiceKeys.record(5))).toEqual(invoiceDetail)
    client.clear()
  })

  it('approves a paired transfer payment and invalidates the paired leg record cache', async () => {
    const pairedDetail = { ...paymentDetail, paired_payment: { id: 10, name: null } }
    const api = vi.fn().mockResolvedValue(pairedDetail)
    stubSession(api)
    const client = new QueryClient()
    client.setQueryData(financePaymentKeys.record(10), { ...paymentDetail, id: 10 })
    const app = createSSRApp({
      async setup() {
        await useFinanceDocumentApprovalAction('payments').mutateAsync({
          id: 9,
          action: 'approve',
          body: { request_id: 11, revision: 2 },
        })
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(api).toHaveBeenCalledWith('/api/v1/finance/payments/9/approval/approve', {
      method: 'POST',
      body: { request_id: 11, revision: 2 },
      schema: FinancePaymentDetailSchema,
    })
    expect(client.getQueryData(financePaymentKeys.record(9))).toEqual(pairedDetail)
    expect(client.getQueryState(financePaymentKeys.record(10))?.isInvalidated).toBe(true)
    client.clear()
  })

  it('approves a cheque payment and invalidates the cheques cache', async () => {
    const chequePayment = { ...paymentDetail, is_cheque: true }
    const api = vi.fn().mockResolvedValue(chequePayment)
    stubSession(api)
    const client = new QueryClient()
    client.setQueryData(financeChequeKeys.record(9), { id: 9 })
    const app = createSSRApp({
      async setup() {
        await useFinanceDocumentApprovalAction('payments').mutateAsync({
          id: 9,
          action: 'approve',
          body: { request_id: 11, revision: 2 },
        })
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(client.getQueryState(financeChequeKeys.record(9))?.isInvalidated).toBe(true)
    client.clear()
  })

  it('posts a paired transfer payment and invalidates the paired leg record cache', async () => {
    const pairedDetail = { ...paymentDetail, state: 'paid' as const, paired_payment: { id: 10, name: 'BNK2/2026/0010' } }
    const api = vi.fn().mockResolvedValue(pairedDetail)
    stubSession(api)
    const client = new QueryClient()
    client.setQueryData(financePaymentKeys.record(10), { ...paymentDetail, id: 10 })
    const app = createSSRApp({
      async setup() {
        await useFinancePaymentPost().mutateAsync(9)
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(client.getQueryData(financePaymentKeys.record(9))).toEqual(pairedDetail)
    expect(client.getQueryState(financePaymentKeys.record(10))?.isInvalidated).toBe(true)
    client.clear()
  })

  it('approves a cheque payment and invalidates the cheques cache', async () => {
    const chequePayment = { ...paymentDetail, is_cheque: true }
    const api = vi.fn().mockResolvedValue(chequePayment)
    stubSession(api)
    const client = new QueryClient()
    client.setQueryData(financeChequeKeys.record(9), { id: 9 })
    const app = createSSRApp({
      async setup() {
        await useFinanceDocumentApprovalAction('payments').mutateAsync({
          id: 9,
          action: 'approve',
          body: { request_id: 11, revision: 2 },
        })
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(client.getQueryState(financeChequeKeys.record(9))?.isInvalidated).toBe(true)
    client.clear()
  })

  it('withdraws an entry approval with reason and updates the entry detail cache', async () => {
    const api = vi.fn().mockResolvedValue(entryDetail)
    stubSession(api)
    const client = new QueryClient()
    const app = createSSRApp({
      async setup() {
        await useFinanceDocumentApprovalAction('entries').mutateAsync({
          id: 7,
          action: 'withdraw',
          body: { request_id: 11, revision: 2, reason: 'تعديل المبلغ' },
        })
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(api).toHaveBeenCalledWith('/api/v1/finance/entries/7/approval/withdraw', {
      method: 'POST',
      body: { request_id: 11, revision: 2, reason: 'تعديل المبلغ' },
      schema: JournalEntryDetailSchema,
    })
    expect(client.getQueryData(financeEntryKeys.record(7))).toEqual(entryDetail)
    client.clear()
  })

  it('creates a default approval process and saves the editor with strict schemas', async () => {
    const binding = { process: { id: 3, name: 'افتراضي', revision: 1, steps: [] }, processes: [], href: '/settings/apps/finance/approvals/vendor_bill/edit', can_manage: true }
    const editor = {
      id: 3, name: 'محدّث', description: '', purpose: 'work', stage_approval_mode: 'per_stage', state: 'published', revision: 2, execution_kind: 'finance_vendor_bill',
      steps: [{ name: 'مرحلة 1', reviewer_ids: [], reviewers: [], ineligible_reviewer_ids: [], resolver: 'finance_reviewers', resolver_label: 'مراجعو المالية' }],
    }
    const api = vi.fn().mockResolvedValueOnce(binding).mockResolvedValueOnce(editor)
    stubSession(api)
    const client = new QueryClient()
    const app = createSSRApp({
      async setup() {
        const createDefault = useCreateDefaultFinanceApprovalProcess()
        const saveEditor = useSaveFinanceApprovalProcessEditor()
        await createDefault.mutateAsync({ kind: 'vendor_bill', revision: 4 })
        await saveEditor.mutateAsync({
          kind: 'vendor_bill',
          body: {
            process_id: 3,
            revision: 1,
            name: 'محدّث',
            stage_approval_mode: 'per_stage',
            steps: [{ name: 'مرحلة 1', resolver: 'finance_reviewers', reviewer_ids: [] }],
          },
        })
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(api).toHaveBeenNthCalledWith(1, '/api/v1/finance/approval-processes/vendor_bill/default', {
      method: 'POST',
      body: { revision: 4 },
      schema: FinanceApprovalProcessBindingSchema,
    })
    expect(api).toHaveBeenNthCalledWith(2, '/api/v1/finance/approval-processes/vendor_bill/editor', {
      method: 'PATCH',
      body: {
        process_id: 3,
        revision: 1,
        name: 'محدّث',
        stage_approval_mode: 'per_stage',
        steps: [{ name: 'مرحلة 1', resolver: 'finance_reviewers', reviewer_ids: [] }],
      },
      schema: FinanceApprovalProcessEditorSchema,
    })
    client.clear()
  })
})
