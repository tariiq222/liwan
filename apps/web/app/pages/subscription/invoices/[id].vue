<script setup lang="ts">
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
import { invoiceLinesView } from '@liwan/commercial-ui/app/utils/invoiceDocument'
import { safeListReturnTo } from '@/composables/useRouteListFilters'
import { bankTransferOutcome, formatSubscriptionMoney, INVOICES_LIST_PATH, invoiceDueOn, invoiceWantsTransfer, refusalCode, refusalKey, riyadhToday, transferClaimState, transferNotice } from '@/utils/subscription'
const { t, locale } = useI18n(); const route = useRoute(); const api = useSubscriptionApi(); const { can, vendorSupport } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('billing.read'))
const id = computed(() => String(route.params.id ?? ''))
const backTo = computed(() => safeListReturnTo(INVOICES_LIST_PATH, route.query.returnTo))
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
const dueOn = computed(() => (underReview.value ? '' : invoiceDueOn(data.value, locale.value)))
const copied = ref('')
async function copy(value: string, key: string) {
  try { await navigator.clipboard.writeText(value); copied.value = key } catch { copied.value = '' }
}
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedRecordPage :title="data?.number ?? t('subscription.invoices.title')" :back-to="backTo" :back-label="t('subscription.invoices.back')" :loading="allowed && pending" :error="allowed ? error : undefined" @retry="refresh">
    <SharedForbiddenState v-if="!allowed" />
    <template v-if="allowed && view" #actions>
      <UButton color="neutral" variant="outline" icon="i-lucide-file-down" :to="{ path: `/subscription/invoices/print/${encodeURIComponent(id)}`, query: { returnTo: backTo } }" :label="t('subscription.invoices.print.download')" data-testid="invoice-download" />
    </template>
    <template v-if="allowed && view">
      <SharedInvoiceLines layout="list" v-bind="view" />
      <p v-if="dueOn" class="text-sm font-medium" data-testid="invoice-due">{{ t(vendorSupport ? 'subscription.invoices.dueOn' : 'subscription.invoices.dueBy', { date: dueOn }) }}</p>
      <UAlert v-if="transferState === 'failed'" color="error" variant="subtle" :title="t('subscription.bankTransfer.error')" data-testid="bank-transfer-error" />
      <p v-else-if="transferState === 'unavailable'" class="text-sm text-muted" data-testid="bank-transfer-unavailable">{{ t('subscription.bankTransfer.unavailable') }}</p>
      <SharedRecordSection v-if="transfer && bank && !underReview" variant="panel" :title="t('subscription.bankTransfer.title')" data-testid="bank-transfer">
        <div class="space-y-3">
          <p v-if="!vendorSupport" class="text-sm text-muted">{{ t('subscription.bankTransfer.hint') }}</p>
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
      <UAlert v-if="underReview" color="info" variant="subtle" icon="i-lucide-file-check" :title="t('subscription.bankTransfer.review.title')" :description="t('subscription.bankTransfer.review.detail')" data-testid="bank-transfer-review" />
      <SharedRecordSection v-if="transfer && claimState.stage === 'awaiting'" variant="panel" :title="t('subscription.bankTransfer.claim.awaiting', { date: claimState.since })" data-testid="bank-transfer-awaiting">
        <p class="text-sm text-muted">{{ t('subscription.bankTransfer.claim.awaitingDetail', { date: claimState.valueDate }) }}</p>
        <p v-if="claimState.reference" class="text-sm text-muted">{{ t('subscription.bankTransfer.claim.awaitingReference', { reference: claimState.reference }) }}</p>
      </SharedRecordSection>
      <SharedRecordSection v-if="transfer && canManage && !underReview" variant="panel" :title="claimState.stage === 'awaiting' ? t('subscription.bankTransfer.claim.update') : t('subscription.bankTransfer.claim.title')" data-testid="bank-transfer-claim">
        <p v-if="claimState.stage === 'instructions'" class="mb-3 text-sm text-muted">{{ t('subscription.bankTransfer.claim.hint') }}</p>
        <form novalidate class="liwan-auto-grid gap-3" @submit.prevent="submitClaim">
          <UFormField :label="t('subscription.bankTransfer.claim.date')" :error="claimDateError" required><UInput v-model="claimDate" type="date" :max="today" :disabled="!hydrated || claimBusy" class="w-full" /></UFormField>
          <UFormField :label="t('subscription.bankTransfer.claim.sender')"><UInput v-model="claimSender" maxlength="200" :disabled="!hydrated || claimBusy" class="w-full" /></UFormField>
          <div class="liwan-span-full"><UButton type="submit" :loading="claimBusy" :disabled="!hydrated || claimBusy">{{ claimState.stage === 'awaiting' ? t('subscription.bankTransfer.claim.update') : t('subscription.bankTransfer.claim.submit') }}</UButton></div>
        </form>
        <UAlert v-if="claimError" class="mt-3" color="error" variant="subtle" role="alert" :title="claimError" data-testid="bank-transfer-claim-error" />
      </SharedRecordSection>
      <SubscriptionSupportNotice v-else-if="transfer && vendorSupport && !underReview" />
    </template>
  </SharedRecordPage>
</template>
