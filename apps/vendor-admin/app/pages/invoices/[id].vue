<script setup lang="ts">
import { invoiceStatusBadge } from '@liwan/commercial-ui/app/utils/commercialBadges'
import { adjustmentStatusBadge, paymentAttemptBadge, transferReviewBadge } from '@/utils/vendorBadges'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { commercialErrorKey } from '@/utils/vendorCommercial'
import { ownerOnlyAccess } from '@/utils/ownerOnly'
import { showsStuckRefund } from '@/utils/stuckRefund'
import { aiTopupRefundable, invoiceHasAiTopup, invoicePrintable, invoicesReturnTo, isNotAvailable, parseTransferAmount, parseUnitsUsed, refundErrorKey, refundRequestBlock, refundRequestDays, transferFormDefaults, validRefundDraft, validRefundReason, validVoidDraft, vendorInvoiceLineViews, voidAction, voidErrorKey, voidReasonKey } from '@/utils/vendorSubscriptions'
import { useVendorSubscriptions } from '@/composables/useVendorSubscriptions'
import { useCopyLink } from '@/composables/useCopyLink'
import { useReceiptDownload } from '@/composables/useReceiptDownload'
import { formatFileSize, receiptProblem, RECEIPT_ACCEPT, recordedTransferOutcomeKey, REJECTION_REASONS, transferReviewState } from '@/utils/vendorTransfers'
import type { RecordedTransferResult, TransferRejectionReason, TransferReviewResult } from '@liwan/commercial-contracts'
import { formatBusinessDate, formatBusinessDateTime } from '@/utils/vendorTime'
definePageMeta({ capability: 'vendor.invoices.read' })
const { t, locale } = useI18n(); const route = useRoute(); const api = useVendorSubscriptions()
const { can } = useVendorContext()
const hydrated = useHydrated()
const canBilling = computed(() => can('vendor.billing.manage'))
// Sales records a transfer with its receipt; finance reviews it and may confirm a transfer itself. The control plane enforces both grants.
const canSales = computed(() => can('vendor.subscriptions.manage'))
const { me } = useAdminSession()
// Voiding ends a debt and may end the subscription: the control plane needs both grants, so the page offers it to neither alone.
const id = computed(() => String(route.params.id))
const backTo = computed(() => invoicesReturnTo(route.query.returnTo))
const { data, error, pending, refresh } = await useAsyncData(() => `vendor:invoice:${id.value}`, () => api.invoice(id.value))
const orderId = computed(() => data.value?.order_id)
const printable = computed(() => (data.value ? invoicePrintable(data.value) : false))
const printTo = computed(() => ({ path: `/invoices/print/${encodeURIComponent(id.value)}`, query: { returnTo: backTo.value } }))
const { data: attempts, error: attemptsError, pending: attemptsPending, refresh: refreshAttempts } = await useAsyncData(
  () => `vendor:invoice-attempts:${id.value}:${orderId.value ?? 'none'}:${canBilling.value}`,
  () => orderId.value && canBilling.value ? api.paymentAttempts(orderId.value) : Promise.resolve(null),
)
const attemptTime = (value: string) => formatBusinessDateTime(value)
const copier = useCopyLink()
const unavailable = computed(() => isNotAvailable(error.value) && !data.value)
// Voiding ends a debt and may end the subscription: the control plane needs both grants, so the page offers it to neither alone.
const voidAccess = computed(() => (unavailable.value ? 'none' as const : ownerOnlyAccess('voidInvoice', can)))
const money = (m: NonNullable<typeof data.value>['total']) => formatCommercialMoney(m, locale.value)
/** Subtotal, the tax line only when the invoice charged one, then the total. Liwan's own invoices carry no tax, so their subtotal is the whole amount and is never called "before tax". */
const totals = computed(() => {
  const invoice = data.value
  if (!invoice) return []
  return [
    { label: t(invoice.tax_label === null ? 'vendor.invoices.subtotalNoTax' : 'vendor.invoices.subtotal'), value: money(invoice.subtotal) },
    ...(invoice.tax_label === null ? [] : [{ label: t('vendor.invoices.taxLine', { label: invoice.tax_label }), value: money(invoice.tax) }]),
    { label: t('vendor.invoices.total'), value: money(invoice.total) },
  ]
})
const date = (v: string | null) => (v ? formatBusinessDate(v) : null)
const refundUntil = computed(() => (data.value?.refund?.until ? formatBusinessDate(data.value.refund.until) : ''))
/**
 * Recording a refund needs only the billing grant. The window is judged once, by the server, when a vendor note is
 * created; a pending note is recordable afterwards whatever the date, and a system note (duplicate charge, payment after
 * cancellation, failed fulfilment) is always recordable.
 */
const canRecordRefund = computed(() => canBilling.value && !unavailable.value)
/** The stated eligibility of the customer's payment: first payment or not, and the deadline or the closed window. */
// Only a paid invoice can be refunded, so the eligibility alert is about a paid one; on an unpaid invoice it would
// claim "this is not the customer's first payment" about a payment that does not exist yet.
const refundEligibility = computed(() => {
  const refund = data.value?.refund
  if (!refund || data.value?.status !== 'paid' || reviewPending.value) return null
  const label = refund.refundable ? t('vendor.invoices.refund.eligibilityRefundable', { date: refundUntil.value })
    : refund.first_payment ? t('vendor.invoices.refund.windowClosed', { days: refund.window_days })
      : t('vendor.invoices.refund.notFirstPayment')
  return { firstPayment: refund.first_payment, refundable: refund.refundable, label }
})
// Asking for the refund of a paid invoice: the server decides whether it is allowed; the page states why it is not.
const requestOpen = ref(false)
const requestReason = ref('')
const requestUnitsUsed = ref('')
// The day the customer asked: the window is judged on it, because the request may have reached us inside the window and been recorded after it closed.
const requestedOn = ref('')
const requestDays = computed(() => refundRequestDays(data.value?.paid_at ?? null))
const requestedOnValid = computed(() => topupMode.value || (/^\d{4}-\d{2}-\d{2}$/.test(requestedOn.value) && requestedOn.value <= requestDays.value.max && (requestDays.value.min === null || requestedOn.value >= requestDays.value.min)))
const requestBusy = ref(false)
const requestFailure = ref<string | undefined>()
// A later AI top-up is refunded through its own route; the form below serves whichever of the two the invoice qualifies for, never both.
const topupMode = computed(() => (data.value ? aiTopupRefundable(data.value) : false))
const requestKey = computed(() => (topupMode.value ? 'vendor.invoices.refund.topup' : 'vendor.invoices.refund.request'))
const requestBlock = computed(() => (data.value && !topupMode.value ? refundRequestBlock(data.value) : null))
const requestBlockText = computed(() => (requestBlock.value ? t(`vendor.invoices.refund.${requestBlock.value}`) : ''))
const canRequestRefund = computed(() => canBilling.value && !unavailable.value && data.value?.status === 'paid' && requestBlock.value === null)
const requestNeedsUnits = computed(() => (data.value ? invoiceHasAiTopup(data.value) : false))
const requestUnits = computed(() => parseUnitsUsed(requestUnitsUsed.value))
const requestUnitsError = computed(() => (requestNeedsUnits.value && requestUnitsUsed.value.trim() && requestUnits.value === null ? t('vendor.invoices.refund.request.unitsUsedInvalid') : undefined))
const requestValid = computed(() => validRefundReason(requestReason.value) && requestedOnValid.value && (!requestNeedsUnits.value || requestUnits.value !== null))
function openRequest() { begin(() => { requestOpen.value = true; requestReason.value = ''; requestUnitsUsed.value = ''; requestedOn.value = requestDays.value.max; requestFailure.value = undefined }) }
function resetRequest() { requestOpen.value = false; requestReason.value = ''; requestUnitsUsed.value = ''; requestedOn.value = '' }
function closeRequest() { resetRequest(); requestFailure.value = undefined }
async function requestRefund() {
  if (!hydrated.value || requestBusy.value || !canRequestRefund.value || !requestValid.value || !data.value) return
  requestBusy.value = true; requestFailure.value = undefined
  try {
    if (topupMode.value && data.value.order_id && requestUnits.value !== null) await api.refundAiTopup(data.value.order_id, { reason: requestReason.value, units_used: requestUnits.value })
    else await api.requestRefund(data.value.id, { reason: requestReason.value, requested_on: requestedOn.value, ...(requestNeedsUnits.value && requestUnits.value !== null ? { units_used: requestUnits.value } : {}) })
    closeRequest()
  } catch (cause) {
    requestFailure.value = t(refundErrorKey(cause))
  } finally {
    // The invoice carries the adjustments; the attempts are read separately. Show the server's state after a refusal too.
    try { await Promise.all([refresh(), refreshAttempts()]) } finally { requestBusy.value = false }
  }
}
// A stuck automatic refund acts on its own row and reloads the invoice afterwards, success or refusal: the server's state decides what is offered next.
const reloadInvoice = () => refresh()
const refundNoteId = ref<string | null>(null)
const refundReference = ref('')
const refundReason = ref('')
const refundBusy = ref(false)
const refundFailure = ref<string | undefined>()
const refundValid = computed(() => validRefundDraft({ reference: refundReference.value, reason: refundReason.value }))
// The server says whether recording this refund ends the subscription (the customer's first payment).
const recordRefundDescription = computed(() => data.value?.refund.locks_subscription
  ? `${t('vendor.invoices.refund.description')} ${t('vendor.invoices.refund.endsSubscription')}` : t('vendor.invoices.refund.description'))
// A bank transfer the vendor saw arrive: reference, the exact amount and the day the money reached the account.
const transferOpen = ref(false)
const transferReference = ref('')
const transferAmount = ref('')
const transferDate = ref('')
const transferBusy = ref(false)
const transferFailure = ref<string | undefined>()
// The amount and the date open pre-filled: only a change from the pre-filled start, or a typed reference, is input to protect.
const transferStart = ref({ amount: '', valueDate: '' })
const transferParsed = computed(() => parseTransferAmount(transferAmount.value, data.value?.total.exponent ?? 2))
// A typed amount the form cannot read says so; an empty one waits for the vendor.
const transferAmountError = computed(() => {
  if (!transferAmount.value.trim() || 'minor' in transferParsed.value) return undefined
  return t(transferParsed.value.issue === 'decimals' ? 'vendor.invoices.transfer.amountDecimals' : 'vendor.invoices.transfer.amountInvalid')
})
const transferValid = computed(() => transferReference.value.trim().length >= 3 && 'minor' in transferParsed.value && /^\d{4}-\d{2}-\d{2}$/.test(transferDate.value))
function openTransfer() {
  begin(() => {
    transferOpen.value = true; transferFailure.value = undefined
    // The invoice total and today in Riyadh are pre-filled; the reference stays empty because the vendor types it from the bank statement, never from the customer's claim.
    const start = data.value ? transferFormDefaults(data.value.total) : { amount: '', valueDate: '', reference: '' }
    transferAmount.value = start.amount; transferDate.value = start.valueDate; transferReference.value = start.reference
    transferStart.value = { amount: start.amount, valueDate: start.valueDate }
  })
}
function resetTransfer() { transferOpen.value = false }
function closeTransfer() { resetTransfer(); transferFailure.value = undefined }
async function recordTransfer() {
  const amount = transferParsed.value
  if (!hydrated.value || transferBusy.value || !canBilling.value || !transferValid.value || !data.value || !('minor' in amount)) return
  transferBusy.value = true; transferFailure.value = undefined
  try {
    await api.recordBankTransfer(data.value.id, { reference: transferReference.value, amount: amount.minor, value_date: transferDate.value })
    closeTransfer()
  } catch (cause) { transferFailure.value = t(commercialErrorKey(cause)) }
  finally { try { await refresh() } finally { transferBusy.value = false } }
}
// The transfer sales recorded with its receipt, and finance's decision on it.
const review = computed(() => data.value?.transfer_review ?? null)
const reviewPending = computed(() => review.value?.state === 'pending')
// While a recorded transfer waits for finance, its review is the only path: no second recording, no direct confirmation, no refund.
const unpaid = computed(() => data.value?.status === 'issued' && !reviewPending.value)
const showRecordTransfer = computed(() => canSales.value && unpaid.value)
const showConfirmTransfer = computed(() => canBilling.value && unpaid.value)
watch(showRecordTransfer, shown => { if (!shown) resetRecord() })
watch(showConfirmTransfer, shown => { if (!shown) resetTransfer() })
const reviewAccess = computed(() => transferReviewState(review.value, { canReview: canBilling.value && !unavailable.value, accountId: me.value?.id }))
const receiptFile = useReceiptDownload()
const recordedOutcome = ref<RecordedTransferResult | null>(null)
const recordOpen = ref(false)
const recordFile = ref<File | null>(null)
const recordReference = ref('')
const recordAmount = ref('')
const recordDate = ref('')
const recordBusy = ref(false)
const recordFailure = ref<string | undefined>()
const recordStart = ref({ amount: '', valueDate: '' })
const fileInput = useTemplateRef<{ reset: () => void }>('recordFileInput')
/** The receipt already stored for the chosen file: a retry after a refused recording does not upload it again. */
const storedReceipt = ref<{ key: string; id: string } | null>(null)
const fileKey = (file: File) => `${file.name}:${file.size}:${file.lastModified}`
const recordParsed = computed(() => parseTransferAmount(recordAmount.value, data.value?.total.exponent ?? 2))
const recordAmountError = computed(() => {
  if (!recordAmount.value.trim() || 'minor' in recordParsed.value) return undefined
  return t(recordParsed.value.issue === 'decimals' ? 'vendor.invoices.transfer.amountDecimals' : 'vendor.invoices.transfer.amountInvalid')
})
const recordFileProblem = computed(() => (recordFile.value ? receiptProblem(recordFile.value) : null))
const recordFileError = computed(() => (recordFileProblem.value ? t(`vendor.invoices.recordedTransfer.receiptProblem.${recordFileProblem.value}`) : undefined))
const recordValid = computed(() => Boolean(recordFile.value) && recordFileProblem.value === null && recordReference.value.trim().length >= 3 && 'minor' in recordParsed.value && /^\d{4}-\d{2}-\d{2}$/.test(recordDate.value))
function openRecord() {
  begin(() => {
    recordOpen.value = true; recordFailure.value = undefined; recordedOutcome.value = null
    const start = data.value ? transferFormDefaults(data.value.total) : { amount: '', valueDate: '', reference: '' }
    recordAmount.value = start.amount; recordDate.value = start.valueDate; recordReference.value = start.reference
    recordStart.value = { amount: start.amount, valueDate: start.valueDate }
  })
}
function resetRecord() { recordOpen.value = false; recordFile.value = null; fileInput.value?.reset() }
function closeRecord() { resetRecord(); recordFailure.value = undefined }
function chooseReceipt(event: Event) { recordFile.value = (event.target as HTMLInputElement).files?.[0] ?? null }
async function recordWithReceipt() {
  const amount = recordParsed.value
  const file = recordFile.value
  if (!hydrated.value || recordBusy.value || !canSales.value || !recordValid.value || !data.value || !file || !('minor' in amount)) return
  recordBusy.value = true; recordFailure.value = undefined
  try {
    const key = fileKey(file)
    if (storedReceipt.value?.key !== key) storedReceipt.value = { key, id: (await api.uploadReceipt(data.value.id, file)).id }
    recordedOutcome.value = await api.recordTransfer(data.value.id, { receipt_id: storedReceipt.value.id, reference: recordReference.value, amount: amount.minor, value_date: recordDate.value })
    closeRecord()
  } catch (cause) { recordFailure.value = t(commercialErrorKey(cause)) }
  finally { try { await refresh() } finally { recordBusy.value = false } }
}
const reviewMode = ref<'approve' | 'reject' | null>(null)
const reviewReason = ref<TransferRejectionReason | undefined>()
const reviewBusy = ref(false)
const reviewFailure = ref<string | undefined>()
const reviewResult = ref<TransferReviewResult | null>(null)
const reviewReasons = computed(() => REJECTION_REASONS.map(value => ({ value, label: t(`vendor.invoices.transferReview.reasons.${value}`) })))
const reviewValid = computed(() => reviewMode.value === 'approve' || (reviewMode.value === 'reject' && reviewReason.value !== undefined))
// What a rejection does depends on whether the transfer already activated the account.
const rejectConsequenceKey = computed(() => `vendor.invoices.transferReview.reject.consequence.${review.value?.activated ? 'activated' : 'held'}`)
const approveHintKey = computed(() => `vendor.invoices.transferReview.approve.hint.${review.value?.activated ? 'activated' : 'held'}`)
function openReview(mode: 'approve' | 'reject') { begin(() => { reviewMode.value = mode; reviewReason.value = undefined; reviewFailure.value = undefined; reviewResult.value = null }) }
function resetReview() { reviewMode.value = null; reviewReason.value = undefined }
function closeReview() { resetReview(); reviewFailure.value = undefined }
// When a block stops being offered (a review began, or another reviewer decided first), its open form and typed draft go with it, as the void form's do,
// so no invisible draft stays dirty or comes back later. The refusal that caused it stays on screen: it is shown outside the block.
watch(() => reviewAccess.value.kind, kind => { if (kind !== 'available') resetReview() })
async function reviewTransfer() {
  if (!hydrated.value || reviewBusy.value || reviewAccess.value.kind !== 'available' || !reviewValid.value || !data.value || !reviewMode.value) return
  reviewBusy.value = true; reviewFailure.value = undefined
  try {
    reviewResult.value = await api.reviewTransfer(data.value.id, reviewMode.value === 'approve' ? { decision: 'approve' } : { decision: 'reject', reason_code: reviewReason.value as TransferRejectionReason })
    closeReview()
  } catch (cause) { reviewFailure.value = t(commercialErrorKey(cause)) }
  finally { try { await Promise.all([refresh(), refreshAttempts()]) } finally { reviewBusy.value = false } }
}
// Finance dismisses what the customer said it sent when no transfer is behind it: a reason code, and a short confirmation of what it does.
const claimDismissOpen = ref(false)
const claimDismissReason = ref<TransferRejectionReason | undefined>()
const claimDismissBusy = ref(false)
const claimDismissFailure = ref<string | undefined>()
const canDismissClaim = computed(() => canBilling.value && !unavailable.value && data.value?.status === 'issued' && Boolean(data.value.bank_transfer_claim))
function openClaimDismiss() { begin(() => { claimDismissOpen.value = true; claimDismissReason.value = undefined; claimDismissFailure.value = undefined }) }
function closeClaimDismiss() { claimDismissOpen.value = false; claimDismissReason.value = undefined; claimDismissFailure.value = undefined }
async function dismissClaim() {
  if (!hydrated.value || claimDismissBusy.value || !canDismissClaim.value || !claimDismissReason.value || !data.value) return
  claimDismissBusy.value = true; claimDismissFailure.value = undefined
  try { await api.dismissTransferClaim(data.value.id, claimDismissReason.value); closeClaimDismiss() }
  catch (cause) { claimDismissFailure.value = t(commercialErrorKey(cause)) }
  finally { try { await refresh() } finally { claimDismissBusy.value = false } }
}
const reviewDone = computed(() => {
  const result = reviewResult.value
  if (!result) return ''
  if (result.decision === 'approve') return t('vendor.invoices.transferReview.approve.done')
  return result.due_at ? t('vendor.invoices.transferReview.reject.done', { date: formatBusinessDate(result.due_at) }) : t('vendor.invoices.transferReview.reject.doneNoDate')
})
// Voiding an unpaid renewal invoice: the server says whether it applies and what blocks it; the vendor picks what happens to the subscription.
const voidState = computed(() => (data.value ? voidAction(data.value, voidAccess.value) : { kind: 'hidden' as const }))
const voidOpen = ref(false)
const voidOutcome = ref('')
const voidReason = ref('')
const voidBusy = ref(false)
const voidFailure = ref<string | undefined>()
const voidOutcomes = computed(() => [{ label: t('vendor.invoices.void.outcomeEnd'), value: 'end' }, { label: t('vendor.invoices.void.outcomeRebill'), value: 'rebill' }])
const voidOutcomeHint = computed(() => (voidOutcome.value === 'end' || voidOutcome.value === 'rebill' ? t(`vendor.invoices.void.outcome${voidOutcome.value === 'end' ? 'End' : 'Rebill'}Hint`) : undefined))
const voidValid = computed(() => validVoidDraft({ outcome: voidOutcome.value, reason: voidReason.value }))
function openVoid() { begin(() => { voidOpen.value = true; voidOutcome.value = ''; voidReason.value = ''; voidFailure.value = undefined }) }
function closeVoid() { voidOpen.value = false; voidOutcome.value = ''; voidReason.value = ''; voidFailure.value = undefined }
// The server decides whether the void is offered: once it is not, the form and its failure go, so neither comes back if the block clears.
watch(() => voidState.value.kind, kind => { if (kind !== 'available') closeVoid() })
async function voidInvoice() {
  if (!hydrated.value || voidBusy.value || voidState.value.kind !== 'available' || !voidValid.value || !data.value) return
  voidBusy.value = true; voidFailure.value = undefined
  try {
    await api.voidRenewalInvoice(data.value.id, { reason: voidReason.value, outcome: voidOutcome.value as 'end' | 'rebill' })
    closeVoid()
  } catch (cause) {
    voidFailure.value = t(voidErrorKey(cause))
  } finally {
    // The server's state decides what is offered next: after a refusal too, and the attempts may have changed.
    try { await Promise.all([refresh(), refreshAttempts()]) } finally { voidBusy.value = false }
  }
}
function openRefund(noteId: string) { begin(() => { refundNoteId.value = noteId; refundReference.value = ''; refundReason.value = ''; refundFailure.value = undefined }) }
function closeRefund() { refundNoteId.value = null; refundReference.value = ''; refundReason.value = ''; refundFailure.value = undefined }
async function recordRefund() {
  if (!hydrated.value || refundBusy.value || !canRecordRefund.value || !refundNoteId.value || !refundValid.value) return
  refundBusy.value = true; refundFailure.value = undefined
  try {
    await api.refundCreditNote(refundNoteId.value, { external_reference: refundReference.value, reason: refundReason.value })
    closeRefund()
  } catch (cause) {
    refundFailure.value = t(refundErrorKey(cause))
  } finally {
    // The note may already have been closed by someone else: always show the server's current state.
    try { await refresh() } finally { refundBusy.value = false }
  }
}
// A form counts (and keeps a draft) only while the page shows it: the request form needs the refund request to be offered, the record form a note the
// server still lets the operator record. When a refresh stops offering one, it closes and its text goes, as the void form's watcher does below.
const requestFormShown = computed(() => requestOpen.value && canRequestRefund.value)
const refundFormShown = computed(() => refundNoteId.value !== null && canRecordRefund.value && Boolean(data.value?.adjustments.some(note => note.id === refundNoteId.value && note.manual_record_allowed)))
watch(requestFormShown, shown => { if (!shown) resetRequest() })
watch(refundFormShown, shown => { if (!shown) closeRefund() })
// One draft at a time: opening a form closes the others, after asking when the open one holds typed input.
const stuckForm = ref<{ note: string; action: 'release' | 'record' } | null>(null)
const stuckDirty = ref(false)
const pendingOpen = ref<(() => void) | null>(null)
const stuckFormShown = computed(() => stuckForm.value !== null && Boolean(data.value?.adjustments.some(note => note.id === stuckForm.value?.note && showsStuckRefund(note, canBilling.value))))
watch(stuckFormShown, shown => { if (!shown) closeStuck() })
function closeStuck() { stuckForm.value = null; stuckDirty.value = false }
function closeForms() { closeRequest(); closeRefund(); closeTransfer(); closeRecord(); closeReview(); closeVoid(); closeStuck() }
function begin(open: () => void) {
  if (dirty.value) { pendingOpen.value = open; return }
  closeForms(); open()
}
function confirmSwitch() { const open = pendingOpen.value; pendingOpen.value = null; closeForms(); open?.() }
function cancelSwitch() { pendingOpen.value = null }
function openStuckForm(note: string, action: 'release' | 'record') { begin(() => { stuckForm.value = { note, action } }) }
function stuckDraft(typed: boolean) { stuckDirty.value = typed }
const dirty = computed(() => Boolean(requestFormShown.value && (requestReason.value.trim() || requestUnitsUsed.value.trim()))
  || Boolean(refundFormShown.value && (refundReason.value.trim() || refundReference.value.trim()))
  || stuckDirty.value
  || Boolean(recordOpen.value && (recordFile.value || recordReference.value.trim() || recordAmount.value !== recordStart.value.amount || recordDate.value !== recordStart.value.valueDate))
  || Boolean(reviewMode.value === 'reject' && reviewReason.value)
  || Boolean(claimDismissOpen.value && claimDismissReason.value)
  || Boolean(transferOpen.value && (transferReference.value.trim() || transferAmount.value !== transferStart.value.amount || transferDate.value !== transferStart.value.valueDate))
  || Boolean(voidOpen.value && (voidReason.value.trim() || voidOutcome.value)))
const badge = computed(() => (data.value ? invoiceStatusBadge(data.value.status, 'vendor.invoices.status') : null))
</script>
<template>
<SharedRecordPage :title="data ? (data.number ?? t('vendor.invoices.draftNumber')) : t('vendor.invoices.details')" :back-to="backTo" :loading="pending" :keep-content="!!data" :error="unavailable ? undefined : error" @retry="refresh">
  <UAlert v-if="unavailable" color="neutral" variant="subtle" icon="i-lucide-clock" :title="t('vendor.invoices.notAvailable')" :description="t('vendor.invoices.notAvailableHint')" />

  <template v-if="data && !unavailable && printable" #actions>
    <UButton color="neutral" variant="outline" icon="i-lucide-printer" :to="printTo" :label="t('vendor.invoices.print.action')" data-testid="invoice-print-open" />
  </template>

  <template v-if="data && !unavailable" #summary>
    <div class="space-y-4" data-testid="invoice-header">
      <div class="flex flex-wrap items-center gap-3">
        <SharedStatusBadge v-if="badge" :tone="badge.tone" :label="t(badge.labelKey)" />
        <span class="text-sm text-muted">{{ t(`vendor.invoices.kind.${data.kind}`) }}</span>
      </div>
      <div class="grid gap-4 sm:grid-cols-2">
        <SharedMetricTile :label="t('vendor.invoices.total')" :value="money(data.total)" icon="i-lucide-receipt" value-dir="ltr" />
        <SharedMetricTile :label="t('vendor.invoices.dueAt')" :value="date(data.due_at)" icon="i-lucide-calendar-clock" />
      </div>
    </div>
  </template>

  <div v-if="data && !unavailable" class="space-y-(--liwan-gap-section)">
    <UAlert color="neutral" variant="subtle" icon="i-lucide-info" :title="t('vendor.invoices.notOfficial')" :description="t('vendor.invoices.notOfficialHint')" data-testid="not-official" />
    <SharedRecordSection :title="t('vendor.invoices.lines')"><SharedInvoiceLines :lines="vendorInvoiceLineViews(data.lines, t, locale)" :totals="totals" /></SharedRecordSection>

    <UAlert v-if="refundEligibility" color="neutral" variant="subtle" icon="i-lucide-info" data-testid="refund-window"
      :title="refundEligibility.firstPayment ? t('vendor.invoices.refund.firstPayment') : t('vendor.invoices.refund.firstPaymentNo')"
      :description="refundEligibility.label" />

    <!-- Only a paid invoice can be refunded; the server judges the window, the first payment and a note already made. -->
    <SharedRecordSection v-if="canBilling && data.status === 'paid' && !reviewPending" :title="t(`${requestKey}.title`)">
      <p class="text-sm text-muted">{{ t(`${requestKey}.hint`) }}</p>
      <SharedInlineConfirm v-if="requestOpen && canRequestRefund" :title="t(`${requestKey}.confirmTitle`)" :description="t(`${requestKey}.confirmHint`)"
        :confirm-label="t(`${requestKey}.confirm`)" :pending="requestBusy" :disabled="!hydrated || requestBusy || !requestValid" @confirm="requestRefund" @cancel="closeRequest">
        <div class="mt-3 space-y-4">
          <UFormField v-if="requestNeedsUnits" :label="t('vendor.invoices.refund.request.unitsUsed')" :help="t('vendor.invoices.refund.request.unitsUsedHint')" :error="requestUnitsError" required><UInput v-model="requestUnitsUsed" inputmode="numeric" dir="ltr" :disabled="!hydrated || requestBusy" class="w-full" data-testid="request-units-used" /></UFormField>
          <UFormField v-if="!topupMode" :label="t('vendor.invoices.refund.request.requestedOn')" :help="t('vendor.invoices.refund.request.requestedOnHint')" :error="requestedOnValid ? undefined : t('vendor.invoices.refund.errors.refund_request_date_invalid')" required>
            <UInput v-model="requestedOn" type="date" :min="requestDays.min ?? undefined" :max="requestDays.max" dir="ltr" :disabled="!hydrated || requestBusy" class="w-full sm:w-48" data-testid="request-refund-date" />
          </UFormField>
          <UFormField :label="t('vendor.invoices.refund.reason')" required><UTextarea v-model="requestReason" :maxlength="1000" :disabled="!hydrated || requestBusy" class="w-full" /></UFormField>
        </div>
      </SharedInlineConfirm>
      <div v-else class="flex flex-wrap items-center gap-3">
        <UButton color="primary" variant="soft" size="sm" :disabled="!hydrated || requestBusy || !canRequestRefund" :aria-describedby="requestBlock ? 'refund-request-blocked' : undefined" data-testid="request-refund-action" :data-refund-kind="topupMode ? 'ai-topup' : 'invoice'" @click="openRequest">{{ t(`${requestKey}.action`) }}</UButton>
        <p v-if="requestBlock" id="refund-request-blocked" class="text-sm text-muted" data-testid="refund-request-blocked">{{ requestBlockText }}</p>
      </div>
    </SharedRecordSection>

    <!-- Refusals sit outside the blocks they came from: a block that disappears (a review began, another reviewer decided first) must not take its refusal along. -->
    <div class="space-y-3" aria-live="polite">
      <UAlert v-if="requestFailure" color="error" variant="subtle" role="alert" :title="requestFailure" data-testid="request-refund-failure" />
      <UAlert v-if="recordFailure" color="error" variant="subtle" role="alert" :title="recordFailure" data-testid="record-transfer-failure" />
      <UAlert v-if="transferFailure" color="error" variant="subtle" role="alert" :title="transferFailure" data-testid="transfer-failure" />
      <UAlert v-if="reviewFailure" color="error" variant="subtle" role="alert" :title="reviewFailure" data-testid="transfer-review-failure" />
    </div>

    <!-- One section for both ways a transfer is entered: sales records it with the customer's receipt (finance reviews it later), finance confirms that the money is already in the account. -->
    <SharedRecordSection v-if="showRecordTransfer || showConfirmTransfer" :title="t('vendor.invoices.bankTransfer.title')" data-testid="bank-transfer-section">
      <div class="divide-y divide-default">
        <div v-if="showRecordTransfer" class="space-y-3 pb-6 last:pb-0" data-testid="record-transfer-block">
          <h3 class="font-medium">{{ t('vendor.invoices.bankTransfer.record.title') }}</h3>
          <p class="text-sm text-muted">{{ t('vendor.invoices.bankTransfer.record.hint') }}</p>
          <SharedInlineConfirm v-if="recordOpen" :title="t('vendor.invoices.recordedTransfer.confirmTitle')" :description="t('vendor.invoices.recordedTransfer.confirmHint')"
            :confirm-label="t('vendor.invoices.recordedTransfer.confirm')" :pending="recordBusy" :disabled="!hydrated || recordBusy || !recordValid" color="primary"
            @confirm="recordWithReceipt" @cancel="closeRecord">
            <div class="mt-3 grid gap-4 sm:grid-cols-2">
              <UFormField class="sm:col-span-2" :label="t('vendor.invoices.recordedTransfer.receipt')" :help="t('vendor.invoices.recordedTransfer.receiptHint')" :error="recordFileError" required>
                <SharedFileField ref="recordFileInput" :accept="RECEIPT_ACCEPT" :label="t('vendor.invoices.recordedTransfer.receiptChoose')" :disabled="!hydrated || recordBusy" data-testid="record-receipt" @change="chooseReceipt" />
                <p v-if="recordFile && !recordFileProblem" class="mt-1 text-xs text-muted tabular-nums"><bdi dir="ltr">{{ formatFileSize(recordFile.size, locale) }}</bdi></p>
              </UFormField>
              <UFormField :label="t('vendor.invoices.transfer.reference')" :help="t('vendor.invoices.recordedTransfer.referenceHint')" required><UInput v-model="recordReference" :maxlength="200" dir="ltr" :disabled="!hydrated || recordBusy" class="w-full" data-testid="record-reference" /></UFormField>
              <UFormField :label="t('vendor.invoices.transfer.amount')" :help="t('vendor.invoices.transfer.amountHint')" :error="recordAmountError" required><UInput v-model="recordAmount" inputmode="decimal" dir="ltr" :disabled="!hydrated || recordBusy" class="w-full" data-testid="record-amount" /></UFormField>
              <UFormField :label="t('vendor.invoices.transfer.valueDate')" required><UInput v-model="recordDate" type="date" dir="ltr" :disabled="!hydrated || recordBusy" class="w-full" data-testid="record-date" /></UFormField>
            </div>
          </SharedInlineConfirm>
          <UButton v-else color="primary" size="sm" :disabled="!hydrated || recordBusy" data-testid="record-transfer-action" @click="openRecord">{{ t('vendor.invoices.recordedTransfer.action') }}</UButton>
            </div>
        <div v-if="showConfirmTransfer" class="space-y-3 pt-6 first:pt-0" data-testid="confirm-transfer-block">
          <h3 class="font-medium">{{ t('vendor.invoices.bankTransfer.confirm.title') }}</h3>
          <p class="text-sm text-muted">{{ t('vendor.invoices.bankTransfer.confirm.hint') }}</p>
          <UAlert v-if="data.bank_transfer_claim" color="info" variant="subtle" icon="i-lucide-landmark" data-testid="bank-transfer-claimed"
            :title="t('vendor.invoices.transfer.claimed', { date: data.bank_transfer_claim.value_date })"
            :description="data.bank_transfer_claim.sender_reference ? t('vendor.invoices.transfer.claimedReference', { reference: data.bank_transfer_claim.sender_reference }) : undefined" />
          <template v-if="canDismissClaim">
            <SharedInlineConfirm v-if="claimDismissOpen" :title="t('vendor.invoices.claimDismiss.title')" :description="t('vendor.invoices.claimDismiss.hint')" :confirm-label="t('vendor.invoices.claimDismiss.confirm')" color="error"
              :pending="claimDismissBusy" :disabled="!hydrated || claimDismissBusy || !claimDismissReason" @confirm="dismissClaim" @cancel="closeClaimDismiss">
              <UFormField class="mt-3" :label="t('vendor.invoices.claimDismiss.reason')" required><USelect v-model="claimDismissReason" :items="reviewReasons" :placeholder="t('vendor.invoices.transferReview.reject.choose')" :disabled="!hydrated || claimDismissBusy" class="w-full" data-testid="claim-dismiss-reason" /></UFormField>
            </SharedInlineConfirm>
            <UButton v-else color="error" variant="soft" size="sm" icon="i-lucide-circle-x" :disabled="!hydrated" data-testid="claim-dismiss-action" @click="openClaimDismiss">{{ t('vendor.invoices.claimDismiss.action') }}</UButton>
          </template>
          <UAlert v-if="claimDismissFailure" color="error" variant="subtle" role="alert" :title="claimDismissFailure" data-testid="claim-dismiss-failure" />
          <SharedInlineConfirm v-if="transferOpen" :title="t('vendor.invoices.transfer.title')" :description="t('vendor.invoices.transfer.confirmHint')"
            :confirm-label="t('vendor.invoices.transfer.confirm')" :pending="transferBusy" :disabled="!hydrated || transferBusy || !transferValid"
            @confirm="recordTransfer" @cancel="closeTransfer">
            <div class="mt-3 grid gap-4 sm:grid-cols-3">
              <UFormField :label="t('vendor.invoices.transfer.reference')" required><UInput v-model="transferReference" :maxlength="200" dir="ltr" :disabled="!hydrated || transferBusy" class="w-full" /></UFormField>
              <UFormField :label="t('vendor.invoices.transfer.amount')" :help="t('vendor.invoices.transfer.amountHint')" :error="transferAmountError" required><UInput v-model="transferAmount" inputmode="decimal" dir="ltr" :disabled="!hydrated || transferBusy" class="w-full" /></UFormField>
              <UFormField :label="t('vendor.invoices.transfer.valueDate')" required><UInput v-model="transferDate" type="date" dir="ltr" :disabled="!hydrated || transferBusy" class="w-full" /></UFormField>
            </div>
          </SharedInlineConfirm>
          <UButton v-else :color="canSales ? 'neutral' : 'primary'" :variant="canSales ? 'outline' : 'soft'" size="sm" :disabled="!hydrated || transferBusy" data-testid="bank-transfer-action" @click="openTransfer">{{ t('vendor.invoices.transfer.action') }}</UButton>
            </div>
      </div>
    </SharedRecordSection>

    <UAlert v-if="recordedOutcome" color="success" variant="subtle" icon="i-lucide-circle-check" role="status" data-testid="recorded-transfer-outcome"
      :title="t(recordedOutcome.replay ? 'vendor.invoices.recordedTransfer.replay' : recordedTransferOutcomeKey(recordedOutcome.state))" />
    <UAlert v-if="reviewDone" color="success" variant="subtle" icon="i-lucide-circle-check" role="status" data-testid="transfer-review-done" :title="reviewDone" />

    <!-- The transfer sales recorded: anyone who reads invoices sees it; only finance decides, and never a transfer it recorded itself. -->
    <SharedRecordSection v-if="review" :title="t('vendor.invoices.transferReview.title')" data-testid="transfer-review">
      <p class="text-sm text-muted">{{ t('vendor.invoices.transferReview.hint') }}</p>
      <div class="mt-3 flex flex-wrap items-center gap-3">
        <SharedStatusBadge :tone="transferReviewBadge(review.state).tone" :label="t(transferReviewBadge(review.state).labelKey)" />
        <span class="text-sm text-muted">{{ t(`vendor.invoices.transferReview.activated.${review.activated ? 'yes' : 'no'}`) }}</span>
      </div>
      <dl class="mt-3 grid gap-3 text-sm sm:grid-cols-2">
        <div><dt class="text-muted">{{ t('vendor.invoices.transferReview.recordedBy') }}</dt><dd><bdi>{{ review.recorded_by_name ?? t('vendor.common.unknown') }}</bdi></dd></div>
        <div><dt class="text-muted">{{ t('vendor.invoices.transfer.reference') }}</dt><dd><bdi dir="ltr" class="select-all font-mono">{{ review.reference }}</bdi></dd></div>
        <div><dt class="text-muted">{{ t('vendor.invoices.transfer.valueDate') }}</dt><dd><bdi dir="ltr">{{ formatBusinessDate(review.value_date) }}</bdi></dd></div>
        <div v-if="review.reviewed_at"><dt class="text-muted">{{ t('vendor.invoices.transferReview.reviewedBy') }}</dt><dd><bdi>{{ review.reviewed_by_name ?? t('vendor.common.unknown') }}</bdi> · {{ attemptTime(review.reviewed_at) }}</dd></div>
        <div v-if="review.reason_code"><dt class="text-muted">{{ t('vendor.invoices.transferReview.reason') }}</dt><dd>{{ t(`vendor.invoices.transferReview.reasons.${review.reason_code}`) }}</dd></div>
      </dl>
      <div class="mt-3 flex flex-wrap items-center gap-3">
        <UButton color="neutral" variant="outline" size="sm" icon="i-lucide-download" :loading="receiptFile.busyId.value === review.receipt_id" :disabled="!hydrated || receiptFile.busyId.value !== null" data-testid="receipt-download" @click="receiptFile.download(review.receipt_id)">{{ t('vendor.invoices.transferReview.download') }}</UButton>
        <UButton v-if="review.replacement_invoice_id" :to="{ path: `/invoices/${encodeURIComponent(review.replacement_invoice_id)}` }" color="neutral" variant="outline" size="sm" icon="i-lucide-receipt" data-testid="replacement-invoice">{{ t('vendor.invoices.transferReview.replacement') }}</UButton>
      </div>
      <p v-if="receiptFile.failureKey.value" role="alert" class="mt-2 text-sm text-error" data-testid="receipt-download-failure">{{ t(receiptFile.failureKey.value) }}</p>
      <template v-if="review.state === 'pending'">
        <UAlert v-if="reviewAccess.kind === 'self'" class="mt-3" color="info" variant="subtle" icon="i-lucide-user-lock" data-testid="transfer-self-review" :title="t('vendor.invoices.transferReview.self')" />
        <p v-else-if="reviewAccess.kind === 'hidden'" class="mt-3 text-sm text-muted" data-testid="transfer-finance-only">{{ t('vendor.invoices.transferReview.financeOnly') }}</p>
        <template v-else>
          <SharedInlineConfirm v-if="reviewMode === 'approve'" class="mt-3" :title="t('vendor.invoices.transferReview.approve.title')" :description="t(approveHintKey)" color="primary"
            :confirm-label="t('vendor.invoices.transferReview.approve.confirm')" :pending="reviewBusy" :disabled="!hydrated || reviewBusy" @confirm="reviewTransfer" @cancel="closeReview" />
          <SharedInlineConfirm v-else-if="reviewMode === 'reject'" class="mt-3" :title="t('vendor.invoices.transferReview.reject.title')" :description="t(rejectConsequenceKey)"
            :confirm-label="t('vendor.invoices.transferReview.reject.confirm')" :pending="reviewBusy" :disabled="!hydrated || reviewBusy || !reviewValid" @confirm="reviewTransfer" @cancel="closeReview">
            <UFormField class="mt-3" :label="t('vendor.invoices.transferReview.reject.reason')" required><USelect v-model="reviewReason" :items="reviewReasons" :placeholder="t('vendor.invoices.transferReview.reject.choose')" :disabled="!hydrated || reviewBusy" class="w-full" data-testid="reject-reason" /></UFormField>
          </SharedInlineConfirm>
          <div v-else class="mt-3 flex flex-wrap items-center gap-3">
            <UButton color="primary" size="sm" :disabled="!hydrated" data-testid="approve-transfer-action" @click="openReview('approve')">{{ t('vendor.invoices.transferReview.approve.action') }}</UButton>
            <UButton color="error" variant="soft" size="sm" :disabled="!hydrated" data-testid="reject-transfer-action" @click="openReview('reject')">{{ t('vendor.invoices.transferReview.reject.action') }}</UButton>
          </div>
        </template>
      </template>
    </SharedRecordSection>

    <!-- An unpaid renewal invoice can be voided instead of paid; a paid one is refunded (above), never voided, so the two never share an invoice. -->
    <SharedRecordSection v-if="voidState.kind !== 'hidden'" :title="t('vendor.invoices.void.title')">
      <p class="text-sm text-muted">{{ t('vendor.invoices.void.hint') }}</p>
      <VendorOwnerOnlyHint v-if="voidState.kind === 'ownerOnly'" class="mt-3" action="voidInvoice" />
      <SharedInlineConfirm v-if="voidOpen && voidState.kind === 'available'" :title="t('vendor.invoices.void.confirmTitle')" :description="t('vendor.invoices.void.confirmHint')"
        :confirm-label="t('vendor.invoices.void.confirm')" :pending="voidBusy" :disabled="!hydrated || voidBusy || !voidValid" @confirm="voidInvoice" @cancel="closeVoid">
        <div class="mt-3 space-y-4">
          <UFormField :label="t('vendor.invoices.void.outcome')" :help="voidOutcomeHint" required><USelect v-model="voidOutcome" :items="voidOutcomes" :placeholder="t('vendor.invoices.void.outcomeChoose')" :disabled="!hydrated || voidBusy" class="w-full" data-testid="void-outcome" /></UFormField>
          <UFormField :label="t('vendor.invoices.void.reasonLabel')" required><UTextarea v-model="voidReason" :maxlength="1000" :disabled="!hydrated || voidBusy" class="w-full" data-testid="void-reason" /></UFormField>
        </div>
      </SharedInlineConfirm>
      <div v-else-if="voidState.kind !== 'ownerOnly'" class="flex flex-wrap items-center gap-3">
        <UButton color="error" variant="soft" size="sm" :disabled="!hydrated || voidBusy || voidState.kind === 'blocked'" :aria-describedby="voidState.kind === 'blocked' ? 'void-blocked' : undefined" data-testid="void-action" @click="openVoid">{{ t('vendor.invoices.void.action') }}</UButton>
        <p v-if="voidState.kind === 'blocked'" id="void-blocked" class="text-sm text-muted" data-testid="void-blocked">{{ t(voidReasonKey(voidState.block)) }}</p>
      </div>
      <UAlert v-if="voidFailure" class="mt-3" color="error" variant="subtle" :title="voidFailure" data-testid="void-failure" />
    </SharedRecordSection>

    <SharedRecordSection v-if="canBilling" :title="t('vendor.invoices.attempts')">
      <SharedPageState :loading="attemptsPending" :error="attemptsError" @retry="refreshAttempts">
        <SharedEmptyState v-if="!attempts?.items.length" :title="t('vendor.invoices.attemptsNone')" icon="i-lucide-credit-card" />
        <ul v-else class="divide-y divide-default">
          <li v-for="attempt in attempts.items" :key="attempt.id" class="flex flex-wrap items-center justify-between gap-3 py-3" data-testid="payment-attempt">
            <SharedStatusBadge :tone="paymentAttemptBadge(attempt.status).tone" :label="t(paymentAttemptBadge(attempt.status).labelKey)" />
            <span class="tabular-nums">{{ money(attempt.amount) }}</span>
            <time :datetime="attempt.created_at" class="text-sm text-muted">{{ attemptTime(attempt.created_at) }}</time>
            <div class="flex w-full flex-wrap items-center gap-2 text-sm text-muted">
              <span>{{ t(`vendor.invoices.attemptKind.${attempt.kind}`) }}</span>
              <template v-if="attempt.provider_ref">
                <bdi dir="ltr" class="select-all font-mono text-default" data-testid="attempt-ref">{{ attempt.provider_ref }}</bdi>
                <UButton type="button" color="neutral" variant="ghost" size="xs" icon="i-lucide-copy" :disabled="!hydrated" :aria-label="t('vendor.invoices.attemptRef.copy')" data-testid="attempt-ref-copy" @click="copier.copy(attempt.provider_ref)" />
                <span v-if="copier.outcomeFor(attempt.provider_ref)" role="status" :class="copier.outcomeFor(attempt.provider_ref) === 'failed' ? 'text-error' : 'text-success'">{{ t(copier.outcomeFor(attempt.provider_ref) === 'copied' ? 'vendor.invoices.attemptRef.copied' : 'vendor.invoices.attemptRef.copyFailed') }}</span>
              </template>
            </div>
          </li>
        </ul>
      </SharedPageState>
    </SharedRecordSection>
    <SharedInlineConfirm v-if="pendingOpen" :title="t('vendor.invoices.switchForm.title')" :description="t('vendor.invoices.switchForm.hint')" :confirm-label="t('vendor.invoices.switchForm.confirm')"
      color="warning" @confirm="confirmSwitch" @cancel="cancelSwitch" data-testid="switch-form-confirm" />
    <SharedRecordSection :title="t('vendor.invoices.adjustments')">
      <p v-if="!data.adjustments.length" class="text-sm text-muted">{{ t('vendor.invoices.adjustmentsNone') }}</p>
      <ul v-else class="divide-y divide-default">
        <li v-for="note in data.adjustments" :key="note.id" class="space-y-3 py-3" data-testid="adjustment">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div class="flex flex-wrap items-center gap-3">
              <SharedStatusBadge :tone="adjustmentStatusBadge(note.status).tone" :label="t(adjustmentStatusBadge(note.status).labelKey)" />
              <span class="text-sm text-muted">{{ t(`vendor.invoices.adjustmentKind.${note.kind}`) }}</span>
              <span class="text-sm text-muted" data-testid="adjustment-origin">{{ t(`vendor.invoices.adjustmentOrigin.${note.origin}`) }}</span>
            </div>
            <span class="tabular-nums">{{ money(note.amount) }}</span>
          </div>
          <p class="text-sm">{{ note.reason }}</p>
          <dl v-if="note.status === 'refunded'" class="grid gap-2 text-sm sm:grid-cols-3" data-testid="refund-record">
            <div><dt class="text-muted">{{ t('vendor.invoices.refund.reference') }}</dt><dd><bdi dir="ltr">{{ note.refund_reference }}</bdi></dd></div>
            <div><dt class="text-muted">{{ t('vendor.invoices.refund.at') }}</dt><dd>{{ note.refunded_at ? attemptTime(note.refunded_at) : '' }}</dd></div>
            <div><dt class="text-muted">{{ t('vendor.invoices.refund.by') }}</dt><dd><bdi dir="ltr">{{ note.refunded_by }}</bdi></dd></div>
          </dl>
          <UAlert v-if="note.automatic_refund?.state === 'in_progress'" color="info" variant="subtle" icon="i-lucide-loader" data-testid="automatic-refund-in-progress"
            :title="t('vendor.invoices.refund.automatic.inProgress')" :description="note.automatic_refund.reason ? t('vendor.invoices.refund.automatic.retrying', { reason: note.automatic_refund.reason }) : undefined" />
          <UAlert v-else-if="note.automatic_refund?.state === 'refunded_recording'" color="success" variant="subtle" icon="i-lucide-circle-check" data-testid="automatic-refund-recording"
            :title="t('vendor.invoices.refund.automatic.recording')" :description="note.automatic_refund.reason ? t('vendor.invoices.refund.automatic.recordingBlocked', { reason: note.automatic_refund.reason }) : undefined" />
          <UAlert v-else-if="note.automatic_refund?.state === 'provider_unverified'" color="warning" variant="subtle" icon="i-lucide-triangle-alert" data-testid="automatic-refund-unverified"
            :title="t('vendor.invoices.refund.automatic.unverified')" :description="t('vendor.invoices.refund.automatic.unverifiedHint')" />
          <UAlert v-else-if="note.automatic_refund?.state === 'failed'" color="warning" variant="subtle" icon="i-lucide-triangle-alert" data-testid="automatic-refund-failed"
            :title="t('vendor.invoices.refund.automatic.failed', { reason: note.automatic_refund.reason ?? '' })" :description="t('vendor.invoices.refund.automatic.failedHint')" />
          <p v-else-if="note.automatic_refund?.state === 'done'" class="text-sm text-muted" data-testid="automatic-refund-done">{{ t('vendor.invoices.refund.automatic.done') }}</p>
          <VendorStuckRefundActions v-if="showsStuckRefund(note, canBilling)" :note="note" :form="stuckForm?.note === note.id ? stuckForm.action : null"
            @open="action => openStuckForm(note.id, action)" @close="closeStuck" @draft="stuckDraft" @changed="reloadInvoice" />
          <template v-if="canBilling && note.manual_record_allowed">
            <SharedInlineConfirm v-if="refundNoteId === note.id && canRecordRefund" :title="t('vendor.invoices.refund.title')" :description="recordRefundDescription" :confirm-label="t('vendor.invoices.refund.confirm')" :pending="refundBusy" :disabled="!hydrated || refundBusy || !refundValid" @confirm="recordRefund" @cancel="closeRefund">
              <div class="mt-3 space-y-4">
                <UFormField :label="t('vendor.invoices.refund.reference')" :help="t('vendor.invoices.refund.referenceHint')" required><UInput v-model="refundReference" :maxlength="200" dir="ltr" :disabled="!hydrated || refundBusy" class="w-full" /></UFormField>
                <UFormField :label="t('vendor.invoices.refund.reason')" required><UTextarea v-model="refundReason" :maxlength="1000" :disabled="!hydrated || refundBusy" class="w-full" /></UFormField>
              </div>
            </SharedInlineConfirm>
            <UButton v-else color="neutral" variant="outline" size="sm" :disabled="!hydrated || refundBusy" data-testid="record-refund-action" @click="openRefund(note.id)">{{ t('vendor.invoices.refund.action') }}</UButton>
          </template>
        </li>
      </ul>
      <UAlert v-if="refundFailure" class="mt-3" color="error" variant="subtle" :title="refundFailure" data-testid="refund-failure" />
      <p class="mt-1 text-xs text-muted">{{ t('vendor.invoices.immutable') }}</p>
    </SharedRecordSection>
    <details class="text-sm"><summary class="cursor-pointer text-muted">{{ t('vendor.customers.technical') }}</summary>
      <dl class="mt-3 space-y-2"><div><dt>{{ t('vendor.invoices.techId') }}</dt><dd dir="ltr">{{ data.id }}</dd></div><div v-if="data.order_id"><dt>{{ t('vendor.invoices.techOrder') }}</dt><dd dir="ltr">{{ data.order_id }}</dd></div></dl>
    </details>
  </div>

  <template v-if="data && !unavailable" #aside>
    <SharedPropertiesPanel>
      <SharedPropertyRow :label="t('vendor.invoices.customer')"><NuxtLink :to="{ path: `/customers/${encodeURIComponent(data.customer_id)}` }" class="hover:underline">{{ data.customer_name }}</NuxtLink></SharedPropertyRow>
      <SharedPropertyRow :label="t('vendor.invoices.period')"><bdi dir="ltr">{{ data.period_start }} → {{ data.period_end }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('vendor.invoices.issuedAt')" :value="date(data.issued_at)" />
      <SharedPropertyRow :label="t('vendor.invoices.paidAt')" :value="date(data.paid_at)" />
    </SharedPropertiesPanel>
  </template>
</SharedRecordPage>
  <SharedUnsavedChanges :dirty="dirty" />
</template>
