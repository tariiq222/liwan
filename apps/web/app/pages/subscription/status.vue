<script setup lang="ts">
import { subscriptionDisplayState } from '@liwan/commercial-contracts'
import { clearPaymentStarted, payPath, paymentWasStarted } from '@/utils/cardPayment'
import { invoiceUnderReview, orderOutcome, refusalCode, refusalKey, subscriptionStateBadge } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t } = useI18n(); const route = useRoute(); const api = useSubscriptionApi(); const { can } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('subscription.read'))
const orderId = computed(() => String(route.query.order ?? ''))
// Read-only: this page only calls GET subscription. A refresh can never create an order or payment attempt.
const { data: loaded, error, pending, refresh } = await useAsyncData(() => `subscription:status:${orderId.value}`, async () => {
  const sub = await api.subscription()
  // A 404 means the order is not this customer's; any other read failure is reported, never shown as settled.
  let read: Awaited<ReturnType<typeof api.order>> | null = null
  let readFailed = false
  // The open order is read too when none is named: the read carries what the customer may do with it (`customer_cancellable`).
  const readId = orderId.value || sub.pending_order?.id
  if (readId) {
    try { read = await api.order(readId) } catch (e: any) { readFailed = (e?.statusCode ?? e?.status) !== 404 }
  }
  // A receipt the sales team recorded for this order's invoice waits for finance: the order status does not carry it, the invoice's transfer details do.
  // Read only while the order awaits payment and the customer may read invoices; a failed read means "not known".
  const open = sub.pending_order ?? null
  const target = read ?? (open && (!orderId.value || open.id === orderId.value) ? open : null)
  let reviewOrderId: string | null = null
  if (target && orderOutcome(target) === 'awaiting_payment' && can('billing.read')) {
    try {
      const invoice = (await api.invoices()).items.find(item => item.order_id === target.id && item.status === 'issued')
      if (invoice && await invoiceUnderReview(id => api.bankTransfer(id), invoice.id)) reviewOrderId = target.id
    } catch { /* not known: the page behaves as before */ }
  }
  return { sub, read, readFailed, reviewOrderId }
}, { immediate: allowed.value, watch: [orderId] })
const data = computed(() => loaded.value?.sub ?? null)
// Without ?order follow the open order. With ?order prefer the read (any state); else the open order if it is that one.
const order = computed(() => {
  const open = data.value?.pending_order ?? null
  if (!orderId.value) return open
  return loaded.value?.read ?? (open && open.id === orderId.value ? open : null)
})
const outcome = computed(() => (order.value ? orderOutcome(order.value) : null))
const underReview = computed(() => Boolean(order.value && loaded.value?.reviewOrderId === order.value.id))
const display = computed(() => {
  const sub = data.value
  if (!sub) return null
  return outcome.value === 'recovering' && sub.pending_order?.id === order.value?.id ? 'activating' : subscriptionDisplayState(sub)
})
// Only when the read failed and the order is no longer open: its result is unknown, which is not a failure.
const readFailed = computed(() => !order.value && Boolean(loaded.value?.readFailed))
const settled = computed(() => !!data.value && !order.value && Boolean(orderId.value) && !readFailed.value)
// The control plane opens a payment attempt only while the order still awaits payment; a declined payment leaves the order payable.
const canRetry = computed(() => outcome.value === 'awaiting_payment' && !underReview.value && can('subscription.manage'))
// Poll while activation or payment confirmation is in flight, one request at a time, for at most POLL_LIMIT_MS.
const POLL_INTERVAL_MS = 5000
const POLL_LIMIT_MS = 5 * 60 * 1000
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => {
  const stopAt = Date.now() + POLL_LIMIT_MS
  timer = setInterval(() => {
    if (Date.now() > stopAt) return clearInterval(timer)
    if (!pending.value && (outcome.value === 'processing' || outcome.value === 'recovering' || outcome.value === 'awaiting_payment')) void refresh()
  }, POLL_INTERVAL_MS)
})
onBeforeUnmount(() => clearInterval(timer))
const OUTCOME_COLOR = { applied: 'success', processing: 'info', recovering: 'info', awaiting_payment: 'warning', cancelled: 'neutral', activation_failed: 'error', refund: 'error', reversed: 'warning' } as const
// This tab opened the card form for the order and the order is still unpaid: the payment did not go through (declined, or the
// bank's check was not finished). Nothing was charged and the order stays payable; the pay page takes another card.
const cameBackUnpaid = ref(false)
function readPaymentStarted() {
  if (!orderId.value || !import.meta.client) { cameBackUnpaid.value = false; return }
  if (outcome.value && outcome.value !== 'awaiting_payment') clearPaymentStarted(window.sessionStorage, orderId.value)
  cameBackUnpaid.value = outcome.value === 'awaiting_payment' && paymentWasStarted(window.sessionStorage, orderId.value)
}
onMounted(readPaymentStarted)
watch(outcome, readPaymentStarted)
// The control plane says which unpaid orders a customer may cancel (`customer_cancellable`: its own first order and an unpaid AI top-up). It stays true during a
// transfer review or an open payment; this page already knows of a review and offers nothing then, and an open payment makes the cancel answer 409, which the page says in words.
const canCancel = computed(() => outcome.value === 'awaiting_payment' && !underReview.value && loaded.value?.read?.customer_cancellable === true && can('subscription.manage'))
const cancelOpen = ref(false); const cancelReason = ref(''); const cancelAttempted = ref(false); const cancelBusy = ref(false); const cancelError = ref<string | undefined>()
// A first order and an unpaid AI top-up are the two orders a customer may cancel; each says what its own cancellation does.
const cancelWording = computed(() => (order.value?.kind === 'ai_topup' ? 'cancelTopup' : 'cancel'))
const validReason = computed(() => cancelReason.value.trim().length >= 3 && cancelReason.value.trim().length <= 1000)
const cancelReasonError = computed(() => (cancelAttempted.value && !validReason.value ? t('subscription.status.cancel.reasonTooShort') : undefined))
async function cancelFirstOrder() {
  if (!hydrated.value || !canCancel.value || !order.value || cancelBusy.value) return
  cancelAttempted.value = true
  if (!validReason.value) return
  cancelBusy.value = true; cancelError.value = undefined
  try { await api.cancelOrder(order.value.id, cancelReason.value); cancelOpen.value = false; cancelReason.value = ''; cancelAttempted.value = false; await refresh() }
  catch (cause) { cancelError.value = t(refusalKey(refusalCode(cause)) ?? 'subscription.status.cancelFailed') } finally { cancelBusy.value = false }
}
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('subscription.status.title')" back-to="/subscription" :back-label="t('settings.sections.billing.subscription')" />
    <SharedForbiddenState v-if="!allowed" />
    <SharedPageState v-else :loading="pending && !loaded" :error="error" @retry="refresh">
      <SharedRecordSection variant="panel" :title="t('subscription.status.order')">
        <template #actions><SharedStatusBadge v-if="display" data-slot="subscription-state" :data-state="display" :tone="subscriptionStateBadge(display).tone" :label="t(subscriptionStateBadge(display).labelKey)" /></template>
        <div class="space-y-4">
          <UAlert v-if="underReview" color="info" variant="subtle" icon="i-lucide-file-check" role="status" data-testid="order-under-review" :title="t('subscription.bankTransfer.review.title')" :description="t('subscription.bankTransfer.review.detail')" />
          <UAlert
            v-else-if="order && outcome" data-testid="order-outcome" :data-outcome="cameBackUnpaid ? 'not_completed' : outcome" variant="subtle"
            :color="cameBackUnpaid ? 'warning' : OUTCOME_COLOR[outcome]"
            :title="t(cameBackUnpaid ? 'subscription.status.notCompleted.title' : `subscription.status.outcomes.${outcome}.title`)" :description="t(cameBackUnpaid ? 'subscription.status.notCompleted.description' : `subscription.status.outcomes.${outcome}.description`)"
          />
          <SharedPropertiesPanel v-if="order && outcome !== 'applied'" data-testid="order-status">
            <SharedPropertyRow :label="t('subscription.status.payment')" :value="t(underReview ? 'subscription.status.payments.under_review' : `subscription.status.payments.${order.payment_state}`)" />
            <SharedPropertyRow :label="t('subscription.status.fulfillment')" :value="t(`subscription.status.fulfillments.${order.fulfillment_state}`)" />
          </SharedPropertiesPanel>
          <UAlert v-else-if="readFailed" color="error" variant="subtle" role="alert" data-testid="order-read-error" :title="t('subscription.status.readError')" />
          <p v-else-if="settled" class="text-sm text-muted" role="status" data-testid="order-settled">{{ t('subscription.status.settled') }}</p>
          <p v-else class="text-sm text-muted" role="status" data-testid="order-empty">{{ t('subscription.status.empty') }}</p>
          <SharedInlineConfirm v-if="canCancel && cancelOpen" :title="t(`subscription.status.${cancelWording}.title`)" :description="t(`subscription.status.${cancelWording}.description`)" :confirm-label="t('subscription.status.cancel.action')" :pending="cancelBusy" :disabled="!hydrated || cancelBusy" @confirm="cancelFirstOrder" @cancel="cancelOpen = false; cancelAttempted = false">
            <UFormField :label="t('subscription.status.cancel.reason')" :error="cancelReasonError" required class="mt-3"><UTextarea v-model="cancelReason" :maxlength="1000" :disabled="!hydrated || cancelBusy" class="w-full" /></UFormField>
          </SharedInlineConfirm>
          <UAlert v-if="cancelError" color="error" variant="subtle" role="alert" :title="cancelError" />
          <div class="flex flex-wrap gap-2">
            <UButton v-if="canCancel && !cancelOpen" color="error" variant="outline" :disabled="!hydrated" @click="cancelOpen = true">{{ t('subscription.status.cancel.action') }}</UButton>
            <UButton v-if="canRetry && order" :to="payPath(order.id)" data-testid="pay-order">{{ t('subscription.status.retryPayment') }}</UButton>
            <UButton v-if="!order || outcome === 'applied' || outcome === 'cancelled' || outcome === 'activation_failed' || outcome === 'refund'" to="/subscription" color="neutral" variant="outline">{{ t('subscription.status.viewSubscription') }}</UButton>
            <UButton v-if="outcome === 'reversed'" to="/subscription/invoices" data-testid="open-invoices">{{ t('subscription.invoices.title') }}</UButton>
            <UButton color="neutral" variant="outline" :loading="pending" :disabled="!hydrated || pending" @click="refresh()">{{ t('subscription.status.refresh') }}</UButton>
          </div>
        </div>
      </SharedRecordSection>
    </SharedPageState>
  </SharedSettingsPage>
</template>
