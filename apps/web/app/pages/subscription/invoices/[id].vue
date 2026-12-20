<script setup lang="ts">
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
import { payPath } from '@/utils/cardPayment'
import { invoiceLinesView } from '@liwan/commercial-ui/app/utils/invoiceDocument'
import { bankTransferOutcome, formatSubscriptionMoney, invoiceDueOn, invoiceWantsTransfer, isTopupOnly, refusalCode, refusalKey, riyadhToday, transferClaimState, transferNotice, transferSections } from '@/utils/subscription'
const { t, locale } = useI18n(); const route = useRoute(); const api = useSubscriptionApi(); const { can } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('billing.read'))
const id = computed(() => String(route.params.id ?? ''))
// Another tenant's invoice id answers 404 from the BFF/control plane; SharedPageState shows "not found", never the data.
const { data, error, pending, refresh } = await useAsyncData(() => `subscription:invoice:${id.value}`, () => api.invoice(id.value), { immediate: allowed.value, watch: [id] })
const view = computed(() => data.value ? invoiceLinesView(data.value, t, locale.value) : null)
// Where to transfer while the invoice is unpaid. The control plane answers 409 `bank_account_unavailable` until the
// vendor fills the account in: that is "not configured", not a failure. Any other refusal is a real error worth showing.
const wantsTransfer = computed(() => invoiceWantsTransfer(allowed.value, data.value))
// The fetch returns the whole answer (instructions and which notice to show) so the server payload alone is enough on
// the client: a component-local ref set inside the fetcher would be lost when the payload is reused without running it.
const { data: answer } = await useAsyncData(() => `subscription:invoice-transfer:${id.value}`, async () => {
  if (!wantsTransfer.value) return { instructions: null, notice: 'none' as const }
  const result = await api.bankTransfer(id.value).then(instructions => ({ instructions }), (cause: unknown) => ({ cause }))
  const outcome = bankTransferOutcome(wantsTransfer.value, result)
  return { instructions: outcome.kind === 'instructions' ? outcome.instructions : null, notice: transferNotice(outcome) }
}, { immediate: allowed.value, watch: [wantsTransfer] })
const transfer = computed(() => answer.value?.instructions ?? null)
const transferState = computed(() => answer.value?.notice ?? 'none')
const amount = computed(() => (transfer.value ? formatSubscriptionMoney({ currency: transfer.value.currency, exponent: transfer.value.exponent, minor: transfer.value.amount_minor }, locale.value) : ''))
// `bank` is null only while a receipt waits for review and no account is configured: the panel below is not drawn then.
const bank = computed(() => transfer.value?.bank ?? null)
const instructions = computed(() => (bank.value ? (locale.value.startsWith('ar') ? bank.value.instructions_ar : bank.value.instructions_en) : ''))
// "I made the transfer": the customer's own claim comes with the instructions; a fresh answer replaces it until the next load.
const canManage = computed(() => can('subscription.manage'))
const claimed = ref<NonNullable<typeof transfer.value>['claim']>(null)
const claim = computed(() => claimed.value ?? transfer.value?.claim ?? null)
const claimState = computed(() => transferClaimState(claim.value, locale.value))
const claimDate = ref(''), claimSender = ref(''), claimError = ref(''), claimBusy = ref(false), claimAttempted = ref(false)
const today = riyadhToday()
const claimDateError = computed(() => (claimAttempted.value && !claimDate.value ? t('subscription.bankTransfer.claim.invalid_value_date') : undefined))
async function submitClaim() {
  if (!hydrated.value || claimBusy.value) return
  claimAttempted.value = true
  if (!claimDate.value) return
  claimError.value = ''; claimBusy.value = true
  try {
    claimed.value = await api.claimBankTransfer(id.value, { value_date: claimDate.value, ...(claimSender.value.trim() ? { sender_reference: claimSender.value.trim() } : {}) })
    claimAttempted.value = false
  }
  catch (cause) { claimError.value = t(refusalKey(refusalCode(cause)) ?? 'subscription.bankTransfer.claim.failed') }
  finally { claimBusy.value = false }
}
// A receipt the sales team recorded waits for finance: the customer is told so, and never sees what sales typed (the control plane does not send it).
const underReview = computed(() => transfer.value?.transfer_under_review === true)
// The day the invoice falls due as the control plane states it: a rejected transfer moves it, so it is never recomputed here.
const sections = computed(() => transferSections({ hasInstructions: Boolean(transfer.value), hasBank: Boolean(bank.value), underReview: underReview.value, claimStage: claimState.value.stage, canManage: canManage.value }))
// An unpaid AI top-up never stops the account and voids itself when it falls due: the invoice says so, and the customer may cancel it now.
const topupUnpaid = computed(() => data.value?.status === 'issued' && isTopupOnly(data.value))
// The control plane says whether the customer may cancel this order (`customer_cancellable`); while a transfer is under review or a payment is open it still says yes and the cancel answers with the reason.
const { data: topupOrder } = await useAsyncData(() => `subscription:invoice-order:${id.value}`, async () => (topupUnpaid.value && data.value?.order_id ? await api.order(data.value.order_id).catch(() => null) : null), { immediate: allowed.value, watch: [id] })
const canCancelTopup = computed(() => topupUnpaid.value && topupOrder.value?.customer_cancellable === true && can('subscription.manage'))
const topupCancelOpen = ref(false); const topupCancelBusy = ref(false); const topupCancelError = ref<string | undefined>()
async function cancelTopup() {
  if (!hydrated.value || topupCancelBusy.value || !canCancelTopup.value || !data.value?.order_id) return
  topupCancelBusy.value = true; topupCancelError.value = undefined
  try { await api.cancelOrder(data.value.order_id, 'The customer cancelled an unpaid AI top-up'); topupCancelOpen.value = false; await refresh() }
  catch (cause) { topupCancelError.value = t(refusalKey(refusalCode(cause)) ?? 'subscription.invoices.topup.cancelFailed'); topupCancelOpen.value = false } finally { topupCancelBusy.value = false }
}
const dueOn = computed(() => (underReview.value ? '' : invoiceDueOn(data.value, locale.value)))
const copied = ref('')
async function copy(value: string, key: string) {
  try { await navigator.clipboard.writeText(value); copied.value = key } catch { copied.value = '' }
}
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedRecordPage :title="data?.number ?? t('subscription.invoices.title')" back-to="/subscription/invoices" :back-label="t('subscription.invoices.back')" :loading="allowed && pending" :error="allowed ? error : undefined" @retry="refresh">
    <SharedForbiddenState v-if="!allowed" />
    <template v-if="allowed && view" #actions>
      <UButton color="neutral" variant="outline" icon="i-lucide-file-down" :to="`/subscription/invoices/print/${encodeURIComponent(id)}`" :label="t('subscription.invoices.print.download')" data-testid="invoice-download" />
    </template>
    <template v-if="allowed && view">
      <SharedInvoiceLines layout="list" v-bind="view" />
      <UAlert v-if="topupUnpaid" color="info" variant="subtle" icon="i-lucide-sparkles" data-testid="topup-unpaid" :title="t('subscription.invoices.topup.title')" :description="t('subscription.invoices.topup.body')" />
      <div v-if="topupUnpaid && data?.order_id && can('subscription.manage')"><UButton :to="payPath(data.order_id)" :disabled="!hydrated" data-testid="topup-pay">{{ t('subscription.standing.actions.pay') }}</UButton></div>
      <template v-if="canCancelTopup">
        <SharedInlineConfirm v-if="topupCancelOpen" :title="t('subscription.invoices.topup.confirmTitle')" :description="t('subscription.invoices.topup.confirmBody')" :confirm-label="t('subscription.invoices.topup.confirm')" color="primary" :pending="topupCancelBusy" :disabled="!hydrated || topupCancelBusy" @confirm="cancelTopup" @cancel="topupCancelOpen = false" />
        <div v-else><UButton color="neutral" variant="outline" :disabled="!hydrated" data-testid="topup-cancel" @click="topupCancelOpen = true">{{ t('subscription.invoices.topup.cancel') }}</UButton></div>
      </template>
      <UAlert v-if="topupCancelError" color="error" variant="subtle" role="alert" :title="topupCancelError" data-testid="topup-cancel-error" />
      <p v-if="dueOn" class="text-sm font-medium" data-testid="invoice-due">{{ t('subscription.invoices.dueBy', { date: dueOn }) }}</p>
      <UAlert v-if="transferState === 'failed'" color="error" variant="subtle" :title="t('subscription.bankTransfer.error')" data-testid="bank-transfer-error" />
      <p v-else-if="transferState === 'unavailable'" class="text-sm text-muted" data-testid="bank-transfer-unavailable">{{ t('subscription.bankTransfer.unavailable') }}</p>
      <SharedRecordSection v-if="sections.instructions && transfer && bank" variant="panel" :title="t('subscription.bankTransfer.title')" data-testid="bank-transfer">
        <div class="space-y-3">
          <p class="text-sm text-muted">{{ t('subscription.bankTransfer.hint') }}</p>
          <p v-if="instructions" class="text-sm">{{ instructions }}</p>
          <dl class="divide-y divide-default">
            <SharedPropertyRow :label="t('subscription.bankTransfer.reference')">
              <span class="inline-flex flex-wrap items-center gap-2">
                <bdi dir="ltr">{{ transfer.reference }}</bdi>
                <UButton type="button" size="xs" color="neutral" variant="outline" :disabled="!hydrated" @click="copy(transfer.reference, 'reference')">{{ copied === 'reference' ? t('subscription.bankTransfer.copied') : t('subscription.bankTransfer.copy') }}</UButton>
              </span>
            </SharedPropertyRow>
            <SharedPropertyRow :label="t('subscription.bankTransfer.amount')"><bdi dir="ltr" class="tabular-nums">{{ amount }}</bdi></SharedPropertyRow>
            <SharedPropertyRow :label="t('subscription.bankTransfer.account')" :value="bank.account_name" />
            <SharedPropertyRow :label="t('subscription.bankTransfer.accountNumber')">
              <span class="inline-flex flex-wrap items-center gap-2">
                <bdi dir="ltr">{{ bank.account_number }}</bdi>
                <UButton type="button" size="xs" color="neutral" variant="outline" :disabled="!hydrated" @click="copy(bank.account_number, 'accountNumber')">{{ copied === 'accountNumber' ? t('subscription.bankTransfer.copied') : t('subscription.bankTransfer.copy') }}</UButton>
              </span>
            </SharedPropertyRow>
            <SharedPropertyRow :label="t('subscription.bankTransfer.iban')">
              <span class="inline-flex flex-wrap items-center gap-2">
                <bdi dir="ltr">{{ bank.iban }}</bdi>
                <UButton type="button" size="xs" color="neutral" variant="outline" :disabled="!hydrated" @click="copy(bank.iban, 'iban')">{{ copied === 'iban' ? t('subscription.bankTransfer.copied') : t('subscription.bankTransfer.copy') }}</UButton>
              </span>
            </SharedPropertyRow>
          </dl>
          <span class="sr-only" role="status" aria-live="polite">{{ copied ? t('subscription.bankTransfer.copied') : '' }}</span>
        </div>
      </SharedRecordSection>
      <UAlert v-if="sections.review" color="info" variant="subtle" icon="i-lucide-file-check" :title="t('subscription.bankTransfer.review.title')" :description="t('subscription.bankTransfer.review.detail')" data-testid="bank-transfer-review" />
      <SharedRecordSection v-if="sections.awaiting" variant="panel" :title="t('subscription.bankTransfer.claim.awaiting', { date: claimState.since })" data-testid="bank-transfer-awaiting">
        <p class="text-sm text-muted">{{ t('subscription.bankTransfer.claim.awaitingDetail', { date: claimState.valueDate }) }}</p>
        <p v-if="claimState.reference" class="text-sm text-muted">{{ t('subscription.bankTransfer.claim.awaitingReference', { reference: claimState.reference }) }}</p>
      </SharedRecordSection>
      <SharedRecordSection v-if="sections.claimForm" variant="panel" :title="claimState.stage === 'awaiting' ? t('subscription.bankTransfer.claim.update') : t('subscription.bankTransfer.claim.title')" data-testid="bank-transfer-claim">
        <p v-if="claimState.stage === 'instructions'" class="mb-3 text-sm text-muted">{{ t('subscription.bankTransfer.claim.hint') }}</p>
        <form novalidate class="liwan-auto-grid gap-3" @submit.prevent="submitClaim">
          <UFormField :label="t('subscription.bankTransfer.claim.date')" :error="claimDateError" required><UInput v-model="claimDate" type="date" :max="today" :disabled="!hydrated || claimBusy" class="w-full" /></UFormField>
          <UFormField :label="t('subscription.bankTransfer.claim.sender')"><UInput v-model="claimSender" maxlength="200" :disabled="!hydrated || claimBusy" class="w-full" /></UFormField>
          <div class="liwan-span-full"><UButton type="submit" :loading="claimBusy" :disabled="!hydrated || claimBusy">{{ claimState.stage === 'awaiting' ? t('subscription.bankTransfer.claim.update') : t('subscription.bankTransfer.claim.submit') }}</UButton></div>
        </form>
        <UAlert v-if="claimError" class="mt-3" color="error" variant="subtle" role="alert" :title="claimError" data-testid="bank-transfer-claim-error" />
      </SharedRecordSection>
    </template>
  </SharedRecordPage>
</template>
