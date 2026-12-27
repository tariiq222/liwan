<script setup lang="ts">
import { canonicalPayRedirect, CARD_CONSENT_KEY, type CardFormSession, clearPaymentStarted, markPaymentStarted, payRefusal, paymentWasStarted } from '@/utils/cardPayment'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { formatSubscriptionMoney, invoiceUnderReview, isStaleTrialCheckout, orderOutcome, payKindKey, refusalCode } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t, locale } = useI18n(); const toast = useToast(); const route = useRoute(); const api = useSubscriptionApi(); const { can, rootCompany, vendorSupport } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('subscription.read'))
const canPay = computed(() => can('subscription.manage'))
// A branch session reads the order but buys nothing: the purchase is the root company's alone (owner decision 2026-11-29).
const rootRequired = computed(() => !canPay.value && !rootCompany.value)
const orderId = computed(() => String(route.params.order ?? ''))
const statusTo = computed(() => ({ path: '/subscription/status', query: { order: orderId.value } }))
// Read-only: opening this page never creates an order, an attempt or a form session. Only "Continue" does.
const { data: loaded, error, pending, refresh } = await useAsyncData(() => `subscription:pay:${orderId.value}`, async () => {
  const order = await api.order(orderId.value).catch((cause: any) => { if ((cause?.statusCode ?? cause?.status) === 404) return null; throw cause })
  // Only an order that can still be paid needs the amount and the trial note. Any other order leaves for its status
  // page, which reads what it needs itself: a failed read here must not hold that redirect on an error never shown.
  if (!order || orderOutcome(order) !== 'awaiting_payment') return { order, invoice: null, subscriptionState: null, underReview: false }
  // The amount, the period and the trial note come from these two reads: a failed one shows the page's error with
  // a retry instead of a payment for a guess. The order itself was readable, so a refusal here (403, 404) is not
  // "this page is forbidden" or "not found": it is raised without its status and the page offers the reload.
  const detail = <T>(read: Promise<T>) => read.catch((cause: unknown) => { throw new Error('subscription_pay_details_unavailable', { cause }) })
  const invoices = can('billing.read') ? (await detail(api.invoices())).items : []
  // Only the state is read: it says whether this is the trial checkout.
  const subscription = await detail(api.subscription())
  const invoice = invoices.find(item => item.order_id === orderId.value && item.status === 'issued') ?? null
  // A receipt the sales team recorded waits for finance: the card is not offered meanwhile. The transfer details are optional here (no bank account is a normal answer), so a failed read only means "not known".
  const underReview = invoice ? await invoiceUnderReview(id => api.bankTransfer(id), invoice.id) : false
  return { order, invoice, subscriptionState: subscription.state ?? null, underReview }
}, { immediate: allowed.value, watch: [orderId] })
const order = computed(() => loaded.value?.order ?? null)
const invoice = computed(() => loaded.value?.invoice ?? null)
// The first payment of a trial checkout ends the trial at once and starts the paid period that day.
const trialCheckout = computed(() => loaded.value?.subscriptionState === 'trialing' && order.value?.kind === 'renewal')
// A trial checkout is payable only on the Riyadh day it was opened: say so on load instead of after the click.
const staleCheckout = computed(() => trialCheckout.value && isStaleTrialCheckout(loaded.value?.subscriptionState, order.value?.created_at))
const outcome = computed(() => (order.value ? orderOutcome(order.value) : null))
const payable = computed(() => outcome.value === 'awaiting_payment')
// A paid, activating or refunded order has nothing to pay: its status page says what happened.
const settledElsewhere = () => Boolean(outcome.value && outcome.value !== 'awaiting_payment' && outcome.value !== 'cancelled')
if (settledElsewhere()) await navigateTo(statusTo.value, { replace: true })
watch(outcome, async () => { if (settledElsewhere()) await navigateTo(statusTo.value, { replace: true }) })

type Phase = 'choose' | 'starting' | 'form' | 'checking' | 'unavailable' | 'expired'
const phase = ref<Phase>('choose')
const saveCard = ref(false)
const autoRenewDenied = ref(false)
const session = ref<CardFormSession | null>(null)
const sessionSavesCard = ref(false)
const failed = ref(false); const forbidden = ref(false); const refusedRootOnly = ref(false); const reviewRefused = ref(false)
const underReview = computed(() => loaded.value?.underReview === true || reviewRefused.value)
const lastAttemptOpened = ref(false)
function startedBefore() { return import.meta.client && paymentWasStarted(window.sessionStorage, orderId.value) }
onMounted(() => { lastAttemptOpened.value = startedBefore() })

// One function opens the form for a given choice. The entry point guards against a second click; the retry after
// `auto_renew_not_allowed` calls this function directly with `saving = false`, so it is never stopped by that guard.
async function openForm(saving: boolean): Promise<void> {
  phase.value = 'starting'; failed.value = false; forbidden.value = false; refusedRootOnly.value = false
  try {
    session.value = await api.startCardPayment(orderId.value, saving)
    sessionSavesCard.value = saving
    markPaymentStarted(window.sessionStorage, orderId.value)
    phase.value = 'form'
  } catch (cause) {
    if (refusalCode(cause) === 'trial_checkout_expired') {
      toast.add({ title: t('subscription.pay.checkoutExpired.title'), description: t('subscription.pay.checkoutExpired.description'), color: 'warning' })
      await navigateTo('/subscription', { replace: true })
      return
    }
    const refusal = payRefusal(cause)
    if (refusal === 'auto_renew_not_allowed' && saving) { autoRenewDenied.value = true; saveCard.value = false; return await openForm(false) }
    if (refusal === 'in_progress') { phase.value = 'checking'; beginChecking(); return }
    if (refusal === 'not_awaiting') { await refresh(); phase.value = 'choose'; return }
    if (refusal === 'form_unavailable') { phase.value = 'unavailable'; return }
    if (refusal === 'under_review') { reviewRefused.value = true; phase.value = 'choose'; return }
    if (refusal === 'root_company_required') { refusedRootOnly.value = true; phase.value = 'choose'; return }
    forbidden.value = refusal === 'forbidden'; failed.value = refusal !== 'forbidden'; phase.value = 'choose'
  }
}
async function start() {
  if (!hydrated.value || !canPay.value || !payable.value || phase.value === 'starting') return
  await openForm(saveCard.value)
}

// A payment may be in flight: look at the order calmly, never offer a second form, and leave once it is settled.
const CHECK_INTERVAL_MS = 5000
const CHECK_LIMIT_MS = 3 * 60 * 1000
const stillChecking = ref(false)
let checkTimer: ReturnType<typeof setInterval> | undefined
function stopChecking() { clearInterval(checkTimer); checkTimer = undefined }
function beginChecking() {
  stopChecking(); stillChecking.value = false
  const stopAt = Date.now() + CHECK_LIMIT_MS
  checkTimer = setInterval(async () => {
    if (Date.now() > stopAt) { stopChecking(); stillChecking.value = true; return }
    try { await refresh() } catch { /* the next look tries again */ }
  }, CHECK_INTERVAL_MS)
}
onBeforeUnmount(stopChecking)
function chooseAgain() { stopChecking(); session.value = null; phase.value = 'choose'; failed.value = false; forbidden.value = false }
watch(outcome, value => { if (value && value !== 'awaiting_payment') { stopChecking(); clearPaymentStarted(window.sessionStorage, orderId.value) } })
// The edge's pay-page exception matches this path with its exact spelling; Vue Router would also match another case, so any
// other spelling is sent to the canonical path (and gets the exception).
definePageMeta({ middleware: ['customer-commercial', (to) => { const canonical = canonicalPayRedirect(to.path); if (canonical) return navigateTo(canonical, { replace: true }) }] })
</script>
<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('subscription.pay.title')" :back-to="statusTo" />
    <SharedForbiddenState v-if="!allowed" />
    <SharedPageState v-else :loading="pending && !loaded" :error="error" @retry="refresh">
      <div v-if="loaded && !order" class="space-y-3" data-testid="pay-not-found">
        <UAlert color="warning" variant="subtle" role="alert" :title="t('subscription.pay.notFound.title')" :description="t('subscription.pay.notFound.description')" />
        <UButton to="/subscription" color="neutral" variant="outline">{{ t('subscription.status.viewSubscription') }}</UButton>
      </div>
      <div v-else-if="order && outcome === 'cancelled'" class="space-y-3" data-testid="pay-cancelled">
        <UAlert color="neutral" variant="subtle" :title="t('subscription.status.outcomes.cancelled.title')" :description="t('subscription.status.outcomes.cancelled.description')" />
        <UButton to="/subscription" color="neutral" variant="outline">{{ t('subscription.status.viewSubscription') }}</UButton>
      </div>
      <div v-else-if="order && payable" class="grid gap-(--liwan-gap-card)">
        <SharedRecordSection variant="panel" :title="t('subscription.pay.order')">
          <SharedPropertiesPanel data-testid="pay-order">
            <SharedPropertyRow :label="t('subscription.pay.what')" :value="t(payKindKey(order.kind, loaded?.subscriptionState))" />
            <SharedPropertyRow v-if="invoice?.period_start && invoice.period_end" :label="t('subscription.pay.period')" :value="t('subscription.pay.periodRange', { start: formatDate(invoice.period_start, 'Asia/Riyadh'), end: formatDate(invoice.period_end, 'Asia/Riyadh') })" data-testid="pay-period" />
            <SharedPropertyRow v-if="invoice?.number" :label="t('subscription.pay.invoice')"><NuxtLink :to="`/subscription/invoices/${encodeURIComponent(invoice.id)}`" class="hover:underline"><bdi dir="ltr">{{ invoice.number }}</bdi></NuxtLink></SharedPropertyRow>
            <SharedPropertyRow :label="t('subscription.pay.amount')"><bdi dir="ltr" class="font-semibold tabular-nums" data-testid="pay-amount">{{ formatSubscriptionMoney(invoice?.total ?? order.due_now, locale) }}</bdi></SharedPropertyRow>
          </SharedPropertiesPanel>
        </SharedRecordSection>

        <SubscriptionSupportNotice v-if="vendorSupport" />

        <div v-if="staleCheckout" class="space-y-3" data-testid="pay-checkout-expired">
          <UAlert color="warning" variant="subtle" role="alert" :title="t('subscription.pay.checkoutExpired.title')" :description="vendorSupport ? undefined : t('subscription.pay.checkoutExpired.description')" />
          <UButton to="/subscription" color="neutral" variant="outline">{{ t('subscription.status.viewSubscription') }}</UButton>
        </div>

        <UAlert v-else-if="rootRequired && !vendorSupport" color="warning" variant="subtle" role="status" data-testid="pay-root-company-required" :title="t('subscription.change.rootCompanyRequired')">
          <template #actions><UButton to="/subscription" color="neutral" variant="outline">{{ t('subscription.status.viewSubscription') }}</UButton></template>
        </UAlert>

        <UAlert v-else-if="!canPay && !vendorSupport" color="warning" variant="subtle" role="status" data-testid="pay-no-permission" :title="t('subscription.pay.noPermission.title')" :description="t('subscription.pay.noPermission.description')" />

        <!-- A receipt recorded for this invoice waits for finance: neither the card nor the bank details are offered, only this notice. -->
        <UAlert v-else-if="underReview" color="info" variant="subtle" icon="i-lucide-file-check" role="status" data-testid="pay-under-review" :title="t('subscription.bankTransfer.review.title')" :description="t('subscription.bankTransfer.review.detail')" />

        <template v-else-if="canPay">
          <UAlert v-if="trialCheckout" color="info" variant="subtle" role="status" data-testid="pay-trial-early" :title="t('subscription.pay.trialPaidStarts')" />
          <UAlert v-if="lastAttemptOpened && phase === 'choose'" color="warning" variant="subtle" role="status" data-testid="pay-not-completed" :title="t('subscription.status.notCompleted.title')" :description="t('subscription.status.notCompleted.description')" />
          <UAlert v-if="forbidden" color="error" variant="subtle" role="alert" :title="t('subscription.pay.forbidden')" />
          <UAlert v-if="refusedRootOnly" color="warning" variant="subtle" role="alert" data-testid="pay-root-company-refused" :title="t('subscription.change.rootCompanyRequired')" />
          <UAlert v-if="failed" color="error" variant="subtle" role="alert" data-testid="pay-failed" :title="t('subscription.pay.failed')" />

          <SharedRecordSection variant="panel" :title="t('subscription.pay.card.title')" data-testid="pay-by-card">
            <div v-if="phase === 'checking'" class="space-y-3" role="status" data-testid="pay-checking">
              <UAlert color="info" variant="subtle" icon="i-lucide-loader-circle" :ui="{ icon: stillChecking ? undefined : 'animate-spin motion-reduce:animate-none' }" :title="t('subscription.pay.checking.title')" :description="t(stillChecking ? 'subscription.pay.checking.still' : 'subscription.pay.checking.description')" />
              <UButton v-if="stillChecking" color="neutral" variant="outline" :disabled="!hydrated" @click="beginChecking(); refresh()">{{ t('subscription.status.refresh') }}</UButton>
            </div>
            <div v-else-if="phase === 'unavailable'" class="space-y-3" data-testid="pay-unavailable">
              <UAlert color="warning" variant="subtle" role="alert" :title="t('subscription.pay.unavailable.title')" :description="t('subscription.pay.unavailable.description')" />
              <UButton color="neutral" variant="outline" :disabled="!hydrated" @click="chooseAgain">{{ t('subscription.pay.tryAgain') }}</UButton>
            </div>
            <div v-else-if="phase === 'expired'" class="space-y-3" data-testid="pay-expired">
              <UAlert color="warning" variant="subtle" role="alert" :title="t('subscription.pay.expired.title')" :description="t('subscription.pay.expired.description')" />
              <UButton :disabled="!hydrated" @click="chooseAgain">{{ t('subscription.pay.expired.again') }}</UButton>
            </div>
            <div v-else-if="phase === 'form' && session" class="space-y-3" data-testid="pay-form">
              <UAlert v-if="autoRenewDenied" color="info" variant="subtle" role="status" data-testid="pay-auto-renew-denied" :title="t('subscription.pay.autoRenewNotAllowed')" />
              <p class="text-sm text-muted" data-testid="pay-choice-fixed">{{ t(sessionSavesCard ? 'subscription.pay.card.willSave' : 'subscription.pay.card.willNotSave') }}</p>
              <SubscriptionPaymentForm :key="session.attempt_id" :session="session" :save-card="sessionSavesCard" @expired="phase = 'expired'" />
              <UButton color="neutral" variant="outline" size="sm" :disabled="!hydrated" data-testid="pay-change-choice" @click="chooseAgain">{{ t('subscription.pay.card.change') }}</UButton>
            </div>
            <div v-else class="space-y-4" data-testid="pay-choose">
              <UAlert v-if="autoRenewDenied" color="info" variant="subtle" role="status" :title="t('subscription.pay.autoRenewNotAllowed')" />
              <p class="text-sm text-muted">{{ t('subscription.pay.card.hint') }}</p>
              <UCheckbox v-if="!autoRenewDenied" v-model="saveCard" data-testid="pay-save-card" :label="t(CARD_CONSENT_KEY)" :disabled="!hydrated || phase === 'starting'" />
              <UButton :disabled="!hydrated || phase === 'starting'" :loading="phase === 'starting'" data-testid="pay-continue" @click="start">{{ t('subscription.pay.card.continue') }}</UButton>
            </div>
          </SharedRecordSection>

          <SharedRecordSection variant="panel" :title="t('subscription.pay.transfer.title')" data-testid="pay-by-transfer">
            <p class="text-sm text-muted">{{ t('subscription.pay.transfer.hint') }}</p>
            <UButton v-if="invoice" class="mt-3" color="neutral" variant="outline" :to="`/subscription/invoices/${encodeURIComponent(invoice.id)}`" data-testid="pay-transfer-link">{{ t('subscription.pay.transfer.action') }}</UButton>
            <p v-else class="mt-3 text-sm text-muted" data-testid="pay-transfer-none">{{ t('subscription.pay.transfer.none') }}</p>
          </SharedRecordSection>
        </template>
      </div>
    </SharedPageState>
  </SharedSettingsPage>
</template>
