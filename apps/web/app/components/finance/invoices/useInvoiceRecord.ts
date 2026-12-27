import { useNow } from '@vueuse/core'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { ApiError } from '@/composables/useApi'
import {
  useCreateFinanceCreditNote,
  useCreateFinanceDebitNote,
  useDeleteFinanceInvoice,
  useFinanceInvoice,
  useFinanceInvoiceTransition,
  useSendFinanceInvoice,
  useFinanceZatcaSubmit,
  type FinanceInvoiceTransition,
} from '@/composables/finance/useFinanceInvoices'
import { recordChildTo } from '@/utils/recordListOrigin'
import { offeredMenuItems, readFinanceActions } from '../financeActions'
import { FINANCE_APPROVAL_STATUS_TONE } from '../approvalErrors'
import { registerPaymentLink } from '../payments/paymentModel'
import { financeErrorMessage } from '../financeErrors'
import { scheduleStatusBadge } from '../schedule/scheduleModel'
import { financeErrorKey, zatcaSubmissionFromDetails } from './invoiceErrors'
import { INVOICE_KINDS, invoiceKindOf, invoiceRecordPath, invoiceTitle, reversedMoveType, type FinanceMoveType } from './invoiceKinds'
import { INVOICE_STATE_TONE, PAYMENT_STATE_TONE, ZATCA_STATE_TONE } from './invoiceTones'
import { zatcaRetryWaitSeconds } from './zatcaRetryWait'

export type Confirmation = 'delete' | 'cancel' | 'reset' | 'debit' | 'credit' | 'send' | null

/**
 * The state of one document's record page: the loaded record, the heading props of SharedRecordPage (state tags, back
 * link), the actions its state and the caller's capabilities allow, and the handlers behind them. The page owns the
 * SharedRecordPage shell; InvoiceRecordActions, InvoiceRecordBody and InvoiceRecordAside draw its slots from this.
 * Every change waits for the server's answer; a refusal is shown inline in the caller's language.
 */
export function useInvoiceRecord(moveType: FinanceMoveType) {
  const route = useRoute()
  const router = useRouter()
  const { t } = useI18n()
  const hydrated = useHydrated()
  const { me } = useMe()

  const kind = INVOICE_KINDS[moveType]
  const id = computed(() => Number(route.params.id))
  const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
  const query = useFinanceInvoice(computed(() => validId.value ? id.value : null))
  const invoice = computed(() => query.data.value)
  // Back goes to the list, or to the record the person came from when a registered application names it (the sales order that made this invoice).
  const origins = useRecordListPaths([kind.listPath])
  const backTo = computed(() => safeReturnTo(route.query.returnTo, kind.listPath, origins.value))
  const actions = computed(() => invoice.value ? readFinanceActions(invoice.value) : null)
  const title = computed(() => invoice.value ? invoiceTitle(invoice.value, t('financeDocuments.draftNumber')) : t(`financeDocuments.kinds.${moveType}.record`))
  const error = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))

  // A document opened under another type's address belongs to that type's pages.
  watch(invoice, record => {
    const own = record && invoiceKindOf(record.move_type)
    if (record && own && own.moveType !== moveType) void router.replace({ path: invoiceRecordPath(record.move_type, record.id), query: route.query })
  })

  const tags = computed<PageHeaderTag[]>(() => {
    const record = invoice.value
    if (!record) return []
    const sched = scheduleStatusBadge(record.schedule)
    return [
      statusTag({ tone: INVOICE_STATE_TONE[record.state], label: t(`financeDocuments.states.${record.state}`) }, 'finance-invoice-state'),
      ...(record.approval.status !== 'not_required' ? [statusTag({ tone: FINANCE_APPROVAL_STATUS_TONE[record.approval.status], label: t(`finance.approval.status.${record.approval.status}`) }, 'finance-invoice-approval-state')] : []),
      ...(sched ? [statusTag({ tone: sched.tone, label: t(sched.labelKey) }, 'finance-invoice-schedule-state')] : []),
      ...(record.state === 'posted' ? [statusTag({ tone: PAYMENT_STATE_TONE[record.payment_state], label: t(`financeDocuments.paymentStates.${record.payment_state}`) }, 'finance-invoice-payment-state')] : []),
      ...(record.zatca ? [statusTag({ tone: ZATCA_STATE_TONE[record.zatca.submission.state], label: `${t('financeDocuments.zatca.short')}: ${t(`financeDocuments.zatcaStates.${record.zatca.submission.state}`)}` }, 'finance-invoice-zatca-state')] : []),
      ...(record.partner ? [{ label: record.partner.name, kind: 'person' as const, icon: 'i-lucide-user', testId: 'finance-invoice-partner' }] : []),
    ]
  })

  const editing = ref(false)
  watch(() => !actions.value?.can('edit') || invoice.value?.approval.frozen, (blocked) => {
    if (blocked) editing.value = false
  })
  const confirming = ref<Confirmation>(null)
  // A document mailed once, or whose mail failed, is mailed again only as an explicit resend, which lives in the menu.
  const mailed = computed(() => invoice.value?.delivery.status === 'sent' || invoice.value?.delivery.status === 'failed')
  watch(() => actions.value?.can('send'), (allowed) => {
    if (!allowed && confirming.value === 'send') confirming.value = null
  })
  const debitReason = ref('')
  const debitCopyLines = ref(true)
  const creditReason = ref('')
  const actionError = ref('')
  const zatcaMessages = ref<ReturnType<typeof zatcaSubmissionFromDetails>>(null)
  // The non-blocking warning of a successful customer-invoice post in warn mode; action-only, never read from the record.
  const creditWarning = ref(false)
  // Another document or another session starts without the previous post's warning.
  watch(id, () => { creditWarning.value = false })
  watch(() => me.value ? `${me.value.company.id}:${me.value.id}` : null, (identity, previous) => {
    if (previous && identity !== previous) creditWarning.value = false
  })

  const transition = useFinanceInvoiceTransition()
  const removal = useDeleteFinanceInvoice()
  const debitNote = useCreateFinanceDebitNote()
  const creditNote = useCreateFinanceCreditNote()
  const zatcaSubmit = useFinanceZatcaSubmit()
  const sending = useSendFinanceInvoice()
  const busy = computed(() => transition.isPending.value || removal.isPending.value || debitNote.isPending.value || creditNote.isPending.value || zatcaSubmit.isPending.value || sending.isPending.value)

  const failure = (cause: unknown) => financeErrorMessage(cause, financeErrorKey, t)
  async function attempt(work: () => Promise<unknown>) {
    if (!hydrated.value || busy.value) return false
    actionError.value = ''
    zatcaMessages.value = null
    creditWarning.value = false
    try {
      await work()
      confirming.value = null
      return true
    } catch (cause) {
      actionError.value = failure(cause)
      zatcaMessages.value = cause instanceof ApiError ? zatcaSubmissionFromDetails(cause.details) : null
      return false
    }
  }
  const change = (action: FinanceInvoiceTransition) => attempt(async () => {
    const saved = await transition.mutateAsync({ id: id.value, action })
    if (action === 'post' && saved.warnings.includes('credit_limit_exceeded')) creditWarning.value = true
  })
  // A refusal can mean the page is behind (already sent, still waiting): read the document again.
  async function send() {
    const resend = mailed.value
    if (!await attempt(() => sending.mutateAsync({ id: id.value, resend }))) void query.refetch()
  }
  async function remove() {
    if (await attempt(() => removal.mutateAsync(id.value))) await navigateTo(backTo.value, { replace: true })
  }
  async function createDebitNote() {
    const record = invoice.value
    if (!record) return
    let created: { id: number; move_type: typeof record.move_type } | undefined
    const reason = debitReason.value.trim()
    const done = await attempt(async () => {
      created = await debitNote.mutateAsync({ id: record.id, body: { copy_lines: debitCopyLines.value, ...(reason ? { reason } : {}) } })
    })
    if (done && created) await navigateTo({ path: invoiceRecordPath(created.move_type, created.id), query: { returnTo: backTo.value } })
  }
  async function createCreditNote() {
    const record = invoice.value
    if (!record) return
    let created: { id: number; move_type: typeof record.move_type } | undefined
    const reason = creditReason.value.trim()
    const done = await attempt(async () => {
      created = await creditNote.mutateAsync({ id: record.id, body: reason ? { reason } : {} })
    })
    if (done && created) await navigateTo({ path: invoiceRecordPath(created.move_type, created.id), query: { returnTo: backTo.value } })
  }
  const sendToZatca = (retry: boolean) => attempt(() => zatcaSubmit.mutateAsync({ id: id.value, retry, retryCount: invoice.value?.zatca?.submission.retry_count ?? 0 }))
  // The server spaces the manual retries; the send and retry buttons stay disabled until its next_retry_at, and the server still refuses an early press.
  const clock = useNow({ interval: 1000 })
  const retryWait = computed(() => invoice.value?.zatca ? zatcaRetryWaitSeconds(invoice.value.zatca.submission, clock.value.getTime()) : 0)

  const menu = computed(() => {
    const served = actions.value
    if (!served) return []
    const set = retryWait.value > 0 ? { ...served, can: (action: Parameters<typeof served.can>[0]) => action !== 'zatca_retry' && action !== 'zatca_submit' && served.can(action) } : served
    return offeredMenuItems(set, [
      ...(mailed.value ? [['send', { label: t('financeDocuments.actions.resend'), icon: 'i-lucide-mail', onSelect: () => { confirming.value = 'send' } }] as const] : []),
      ['debit_note', { label: t('financeDocuments.actions.debitNote'), icon: 'i-lucide-file-plus-2', onSelect: () => { confirming.value = 'debit' } }],
      ['credit_note', { label: t('financeDocuments.actions.creditNote'), icon: 'i-lucide-file-minus-2', onSelect: () => { confirming.value = 'credit' } }],
      ['zatca_submit', { label: t('financeDocuments.actions.zatcaSubmit'), icon: 'i-lucide-send', onSelect: () => { void sendToZatca(false) } }],
      ['zatca_retry', { label: t('financeDocuments.actions.zatcaRetry'), icon: 'i-lucide-refresh-cw', onSelect: () => { void sendToZatca(true) } }],
      ['reset_to_draft', { label: t('financeDocuments.actions.resetToDraft'), icon: 'i-lucide-undo-2', destructive: true, onSelect: () => { confirming.value = 'reset' } }],
      ['cancel', { label: t('financeDocuments.actions.cancel'), icon: 'i-lucide-ban', destructive: true, onSelect: () => { confirming.value = 'cancel' } }],
      ['delete', { label: t('financeDocuments.actions.delete'), icon: 'i-lucide-trash-2', destructive: true, onSelect: () => { confirming.value = 'delete' } }],
    ])
  })

  return reactive({
    // SharedRecordPage heading props: `v-bind="record.header"`.
    header: reactive({
      keepContent: computed(() => !!invoice.value),
      title,
      tags,
      backTo,
      loading: query.isLoading,
      error,
    }),
    retry: () => { void query.refetch() },
    invoice,
    actions,
    menu,
    title,
    backTo,
    busy,
    hydrated,
    editing,
    confirming,
    mailed,
    debitReason,
    debitCopyLines,
    creditReason,
    actionError,
    zatcaMessages,
    creditWarning,
    paymentTo: computed(() => registerPaymentLink([id.value], route.fullPath)),
    pdfHref: computed(() => `/api/v1/finance/invoices/${id.value}/pdf`),
    // A credit note reverses an invoice or a bill, so its origin opens under the invoice's own type.
    creditOriginTo: computed(() => invoice.value?.credit_origin ? { path: invoiceRecordPath(reversedMoveType(invoice.value.move_type), invoice.value.credit_origin.id), query: { returnTo: backTo.value } } : null),
    debitOriginTo: computed(() => invoice.value?.debit_origin ? { path: invoiceRecordPath(invoice.value.move_type, invoice.value.debit_origin.id), query: { returnTo: backTo.value } } : null),
    // The sales order this document was made from (the Sales bridge), coming back to this document.
    sourceOrderTo: computed(() => invoice.value?.source_order ? { path: `/sales/${invoice.value.source_order.id}`, query: { returnTo: route.path } } : null),
    scheduleTo: computed(() => validId.value && (moveType === 'out_invoice' || moveType === 'in_invoice')
      ? recordChildTo(`${invoiceRecordPath(moveType, id.value)}/schedule`, route.query, origins.value, route.hash)
      : null),
    scheduleOriginTo: computed(() => {
      const originId = invoice.value?.schedule.origin_id
      return originId && originId !== invoice.value?.id ? { path: invoiceRecordPath(invoice.value!.move_type, originId), query: { returnTo: backTo.value } } : null
    }),
    posting: transition.isPending,
    removing: removal.isPending,
    creatingDebitNote: debitNote.isPending,
    creatingCreditNote: creditNote.isPending,
    sending: sending.isPending,
    change,
    remove,
    createDebitNote,
    createCreditNote,
    send,
  })
}

export type InvoiceRecordState = ReturnType<typeof useInvoiceRecord>
