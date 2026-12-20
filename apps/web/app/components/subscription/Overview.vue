<script setup lang="ts">
import { payPath } from '@/utils/cardPayment'
import { changeDueNow, changeRequestTo, dayBefore, invoiceUnderReview, openSubscriptionInvoice, pendingAgreementPayment, subscriptionStateBadge } from '@/utils/subscription'
import { cancelBlockedBy, headerRequestButton, subscriptionStanding } from '@/utils/subscriptionStanding'
import { subscriptionDisplayState } from '@liwan/commercial-contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { deletionErrorKey, formatSubscriptionMoney, orderOutcome, refusalCode, refusalKey } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t, locale } = useI18n(); const api = useSubscriptionApi(); const { can, canRequest, readOnly, rootCompany } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('subscription.read'))
// A request just sent returns here with `?request=sent`; the confirmation stays until it is closed.
const route = useRoute()
const requestSent = computed(() => route.query.request === 'sent')
const dismissRequestSent = () => navigateTo({ path: '/subscription', query: {} }, { replace: true })
const { can: canAccess } = useAccess()
const isMissing = (cause: any) => (cause?.statusCode ?? cause?.status ?? cause?.response?.status) === 404
const { data, error, pending, refresh } = await useAsyncData('subscription:overview', async () => {
  // A secondary section that fails is reported as failed, never shown as empty.
  const failed = new Set<'agreement' | 'usage' | 'branches' | 'invoices'>()
  const soft = <T,>(key: 'agreement' | 'usage' | 'branches' | 'invoices', request: Promise<T>) => request.catch(() => { failed.add(key); return null })
  const [sub, agreement, usage, branches, invoices] = await Promise.all([
    api.subscription().catch((cause: any) => { if (isMissing(cause)) return null; throw cause }),
    soft('agreement', api.agreement()), soft('usage', api.usage()), soft('branches', api.branches()),
    can('billing.read') ? soft('invoices', api.invoices()) : Promise.resolve(null),
  ])
  // A receipt the sales team recorded waits for finance: the notice says so instead of asking for payment. Not known (no bank answer) reads as no review.
  const open = openSubscriptionInvoice(invoices?.items)
  const underReview = open ? await invoiceUnderReview(id => api.bankTransfer(id), open.id) : false
  return { sub, agreement, usage, branches, invoices, underReview, failed }
}, { immediate: allowed.value })
// A change made here (cancel, resume, a deletion request, a removed card) also changes what the shell notice says.
const refreshShellNotice = useRefreshShellNotice()
async function reload() { await refresh(); await refreshShellNotice() }
const display = computed(() => {
  const sub = data.value?.sub
  if (!sub) return null
  return sub.pending_order && orderOutcome(sub.pending_order) === 'recovering' ? 'activating' : subscriptionDisplayState(sub)
})
// The one action block: only when the customer must act on an order (payment due or activation failed).
const stateBadge = computed(() => (display.value ? subscriptionStateBadge(display.value) : null))
const needsAction = computed(() => display.value === 'awaiting_payment' || display.value === 'failed')
const agreement = computed(() => data.value?.agreement ?? null)
// An AI balance is bought by the root company's manager while the subscription runs and its agreement holds the AI application.
// The agreement waiting to start: where it stands on payment, and what a change asks now (only when its open order says so).
const pendingPayment = computed(() => {
  const pending = agreement.value?.pending, sub = data.value?.sub
  return pending && sub ? pendingAgreementPayment({ agreement: pending, sub, invoice: openSubscriptionInvoice(data.value?.invoices?.items), underReview: data.value?.underReview ?? false }) : null
})
const pendingDueNow = computed(() => (agreement.value?.active ? changeDueNow(data.value?.sub?.pending_order) : null))
const pendingTitle = computed(() => (agreement.value?.pending?.starts === 'renewal' ? 'pendingRenewalTitle' : agreement.value?.active ? 'pendingChangeTitle' : 'pendingPaymentTitle'))
const pendingHint = computed(() => (agreement.value?.pending?.starts === 'renewal' ? 'hintRenewal' : agreement.value?.active ? 'hintChangePayment' : 'hintFirstPayment'))
const PAYMENT_TONE = { awaiting_payment: 'warning', under_review: 'info', trial_running: 'neutral' } as const
const canBuyAiBalance = computed(() => can('subscription.manage') && ['active', 'trialing'].includes(data.value?.sub?.state ?? '') && Boolean(agreement.value?.active?.apps.includes('ai')))
// The one notice of where the subscription stands: the trial, the first invoice, a stop for non-payment, or the end.
// Invoices that could not be read are not "no invoices": the reader may not read billing, or the read failed (and can be tried again).
const unreadReason = computed<'forbidden' | 'failed'>(() => (data.value?.failed.has('invoices') ? 'failed' : 'forbidden'))
const standing = computed(() => (data.value?.sub ? subscriptionStanding({ sub: data.value.sub, invoices: data.value.invoices?.items ?? null, underReview: data.value.underReview, unreadReason: unreadReason.value }) : null))
const requestButton = computed(() => headerRequestButton(standing.value))
// A scheduled deletion shows, with its date and the withdraw button, in whatever state the subscription is, to whoever may withdraw it. A stopped or
// ended workspace is not offered a NEW deletion request here: the panel opens only for one that is already open.
const deletionPanelShown = computed(() => can('tenant.delete') && (Boolean(data.value?.sub?.deletion) || !['suspended', 'cancelled'].includes(data.value?.sub?.state ?? '')))
const cancelBlocker = computed(() => (data.value?.sub ? cancelBlockedBy({ sub: data.value.sub, invoices: data.value.invoices?.items ?? null }) : null))
const cancelBusy = ref(false); const cancelError = ref<string | undefined>()
async function changeCancellation(action: 'cancel' | 'resume', reason?: string) {
  if (!hydrated.value || cancelBusy.value || !can('subscription.manage')) return
  cancelBusy.value = true; cancelError.value = undefined
  try { await (action === 'cancel' ? api.cancelSubscription(reason) : api.resumeSubscription()); await reload() }
  catch (cause) { cancelError.value = t(refusalKey(refusalCode(cause)) ?? 'subscription.cancel.failed') } finally { cancelBusy.value = false }
}
const deletionBusy = ref(false); const deletionError = ref<string | undefined>()
async function changeDeletion(action: 'request' | 'confirm' | 'withdraw', input?: { code: string; companyName: string }) {
  if (!hydrated.value || deletionBusy.value || !can('tenant.delete')) return
  deletionBusy.value = true; deletionError.value = undefined
  try {
    if (action === 'request') await api.requestDeletion()
    else if (action === 'confirm' && input) await api.confirmDeletion(input)
    else await api.withdrawDeletion()
    await reload()
  } catch (cause) { deletionError.value = t(deletionErrorKey(refusalCode(cause))) } finally { deletionBusy.value = false }
}
const removeBusy = ref(false); const removeFailure = ref<'not_removed' | 'failed' | null>(null)
// The provider could not delete the card (503): the card is still saved and renewals still charge it.
async function removeCard() {
  const card = data.value?.sub?.auto_renew.payment_method
  if (!hydrated.value || removeBusy.value || !can('subscription.manage') || !card) return
  removeBusy.value = true; removeFailure.value = null
  try { await api.removeCard(card.id); await reload() }
  catch (cause: any) { removeFailure.value = (cause?.statusCode ?? cause?.status) === 503 || refusalCode(cause) === 'provider_unavailable' ? 'not_removed' : 'failed' } finally { removeBusy.value = false }
}
const arBusy = ref(false); const arError = ref<unknown>(null)
async function setAutoRenew(enabled: boolean) {
  if (!hydrated.value || arBusy.value || !can('subscription.manage')) return
  arBusy.value = true; arError.value = null
  try { await api.setAutoRenew(enabled); await reload() } catch (cause) { arError.value = cause } finally { arBusy.value = false }
}
</script>
<template>
  <SharedPageHeader :title="t('subscription.title')">
    <template #actions><UButton v-if="canRequest && requestButton !== 'hidden'" :to="changeRequestTo()" icon="i-lucide-message-square-plus" :color="requestButton === 'primary' ? 'primary' : 'neutral'" :variant="requestButton === 'primary' ? 'solid' : 'outline'" :disabled="!hydrated" data-testid="change-subscription">{{ t('subscription.summary.change') }}</UButton></template>
  </SharedPageHeader>
  <SharedForbiddenState v-if="!allowed" />
  <SharedPageState v-else :loading="pending" :error="error" @retry="refresh">
    <UAlert v-if="requestSent" class="mb-(--liwan-gap-card)" color="success" variant="subtle" icon="i-lucide-circle-check" role="status" data-testid="request-sent" :title="t('subscription.request.sentTitle')" :description="t('subscription.request.sentBody')" close @update:open="dismissRequestSent" />
    <p v-if="!canRequest" class="mb-(--liwan-gap-card) text-sm text-muted" data-testid="ask-subscription-manager">{{ t('subscription.request.askManager') }}</p>
    <div v-if="data && !data.sub" class="grid gap-(--liwan-gap-card)">
      <SharedRecordSection variant="panel" :title="t('subscription.summary.details')">
        <p class="text-sm text-muted">{{ t('subscription.summary.none') }}</p>
        <UButton v-if="canRequest" class="mt-3" :to="changeRequestTo()" :disabled="!hydrated">{{ t('subscription.summary.subscribeNow') }}</UButton>
      </SharedRecordSection>
    </div>
    <div v-else-if="data && data.sub" class="grid gap-(--liwan-gap-card)">
      <UAlert v-if="readOnly" color="info" variant="subtle" :title="t('subscription.summary.accountReadOnly')" />
      <SubscriptionStandingNotice v-if="standing" :standing="standing" :can-pay="can('subscription.manage')" :can-request="canRequest" :can-export="canAccess('tenant.export') && rootCompany" :hydrated="hydrated" @retry="refresh()" />
      <SharedRecordSection
        v-if="data.sub.pending_order || data.sub.target" :variant="needsAction ? 'action' : 'tinted'" data-testid="pending-change"
        :title="t('subscription.summary.pending')" :description="t('subscription.summary.pendingHint')"
      >
        <template v-if="data.sub.pending_order" #actions><UButton size="sm" :color="needsAction ? 'primary' : 'neutral'" :variant="needsAction ? 'solid' : 'outline'" :to="{ path: '/subscription/status', query: { order: data.sub.pending_order.id } }">{{ t('subscription.summary.viewStatus') }}</UButton></template>
      </SharedRecordSection>
      <SharedRecordSection v-if="data.failed.has('agreement') || agreement?.active || !agreement?.pending" variant="panel" :title="t('subscription.agreement.title')" :description="t('subscription.agreement.hint')" data-testid="agreement"><template #actions><SharedStatusBadge v-if="display && stateBadge" data-slot="subscription-state" :data-state="display" :tone="stateBadge.tone" :label="t(stateBadge.labelKey)" /></template>
        <UAlert v-if="data.failed.has('agreement')" color="warning" variant="subtle" role="status" :title="t('subscription.sectionError')" />
        <SubscriptionAgreement v-else-if="agreement?.active" :agreement="agreement.active" :renewal-at="data.sub.renewal_at" />
        <p v-else class="text-sm text-muted">{{ t('subscription.summary.none') }}</p>
      </SharedRecordSection>
      <!-- With nothing in force (an unpaid first deal) this is the one agreement card; beside an agreement in force it is the change that waits. -->
      <SharedRecordSection v-if="agreement?.pending" :variant="agreement.active ? 'tinted' : 'panel'" :title="t(`subscription.agreement.${pendingTitle}`)" :description="t(`subscription.agreement.${pendingHint}`)" data-testid="pending-agreement">
        <template v-if="!agreement.active && display && stateBadge && pendingPayment?.state === 'none'" #actions><SharedStatusBadge data-slot="subscription-state" :data-state="display" :tone="stateBadge.tone" :label="t(stateBadge.labelKey)" /></template>
        <SubscriptionAgreement :agreement="agreement.pending" :renewal-at="data.sub.renewal_at" :first-deal="!agreement.active" :due-now="pendingDueNow" waiting />
        <div v-if="pendingPayment && pendingPayment.state !== 'none'" class="mt-3 flex flex-wrap items-center gap-3" data-testid="pending-agreement-payment" :data-state="pendingPayment.state">
          <SharedStatusBadge :tone="PAYMENT_TONE[pendingPayment.state]" variant="subtle" :label="t(`subscription.agreement.paymentState.${pendingPayment.state}`)" />
          <p class="min-w-0 flex-1 basis-60 text-sm text-muted">{{ t(`subscription.agreement.paymentHint.${pendingPayment.state}`) }}</p>
          <UButton v-if="pendingPayment.state === 'awaiting_payment' && can('subscription.manage')" :to="payPath(pendingPayment.orderId)" icon="i-lucide-credit-card" :disabled="!hydrated" data-testid="pending-agreement-pay">{{ t('subscription.agreement.pay') }}</UButton>
          <UButton v-else-if="pendingPayment.state === 'under_review' && can('subscription.manage')" :to="`/subscription/invoices/${encodeURIComponent(pendingPayment.invoiceId)}`" color="neutral" variant="outline" data-testid="pending-agreement-invoice">{{ t('subscription.agreement.viewInvoice') }}</UButton>
        </div>
      </SharedRecordSection>
      <SharedRecordSection v-if="canBuyAiBalance" variant="panel" :title="t('subscription.topup.title')" :description="t('subscription.topup.hint')" data-testid="ai-balance">
        <UButton to="/subscription/ai-balance" icon="i-lucide-sparkles" color="neutral" variant="outline" :disabled="!hydrated">{{ t('subscription.topup.buy') }}</UButton>
      </SharedRecordSection>
      <SharedRecordSection id="storage-usage" :title="t('subscription.usage.title')">
        <SubscriptionUsagePanel v-if="data.usage" :usage="data.usage" />
        <UAlert v-else color="warning" variant="subtle" role="status" :title="t(data.failed.has('usage') ? 'subscription.sectionError' : 'subscription.usage.unavailableNote')" />
      </SharedRecordSection>
      <SharedRecordSection variant="list" :title="t('subscription.branches.title')"><template #actions><UButton to="/subscription/branches" color="neutral" variant="link">{{ t('subscription.branches.title') }}</UButton></template>
        <SubscriptionBranchSummary v-if="data.branches" :summary="data.branches" />
        <UAlert v-else-if="data.failed.has('branches')" class="m-(--liwan-card-pad)" color="warning" variant="subtle" role="status" :title="t('subscription.sectionError')" />
      </SharedRecordSection>
      <SharedRecordSection v-if="data.invoices || data.failed.has('invoices')" variant="list" :title="t('subscription.invoices.preview')"><template #actions><UButton to="/subscription/invoices" color="neutral" variant="link">{{ t('subscription.invoices.all') }}</UButton></template>
        <UAlert v-if="!data.invoices" class="m-(--liwan-card-pad)" color="warning" variant="subtle" role="status" :title="t('subscription.sectionError')" />
        <p v-else-if="!data.invoices.items.length" class="p-(--liwan-card-pad) text-sm text-muted">{{ t('subscription.invoices.empty') }}</p>
        <ul v-else class="divide-y divide-default"><li v-for="inv in data.invoices.items.slice(0, 3)" :key="inv.id" class="flex items-center justify-between gap-3 px-(--liwan-card-pad) py-3"><NuxtLink :to="`/subscription/invoices/${encodeURIComponent(inv.id)}`" class="font-medium hover:underline">{{ inv.number ?? inv.id }}</NuxtLink><span class="tabular-nums">{{ formatSubscriptionMoney(inv.total, locale) }}</span></li></ul>
      </SharedRecordSection>
      <UAlert v-if="data.sub.cancellation" data-testid="cancelled-banner" color="warning" variant="subtle" icon="i-lucide-calendar-x" :title="t('subscription.cancel.endsTitle', { lastDay: formatDate(dayBefore(data.sub.cancellation.effective_on), 'Asia/Riyadh') })" :description="t('subscription.cancel.endsBody')" />
      <SharedRecordSection v-if="cancelBlocker" variant="panel" :title="t('subscription.cancel.title')" data-testid="cancel-blocked">
        <UAlert color="warning" variant="subtle" icon="i-lucide-receipt" :title="t('subscription.cancel.refusals.used_period_unpaid')">
          <template #actions><UButton size="sm" color="neutral" variant="outline" :to="`/subscription/invoices/${encodeURIComponent(cancelBlocker.id)}`">{{ t('subscription.standing.actions.invoice') }}</UButton></template>
        </UAlert>
      </SharedRecordSection>
      <SharedRecordSection v-if="data.sub.cancellation || data.sub.cancellable" variant="panel" :title="t('subscription.cancel.title')">
        <SubscriptionCancelPanel :cancellation="data.sub.cancellation ?? null" :cancellable="data.sub.cancellable ?? false" :renewal-on="data.sub.renewal_at" :can-manage="can('subscription.manage')"
          :pending="cancelBusy" :hydrated="hydrated" :error="cancelError" @cancel="changeCancellation('cancel', $event)" @resume="changeCancellation('resume')" />
      </SharedRecordSection>
      <SharedRecordSection variant="panel" :title="t('subscription.paymentMethod.title')" data-testid="payment-method">
        <SubscriptionPaymentMethodPanel :card="data.sub.auto_renew.payment_method" :auto-renew="data.sub.auto_renew.enabled" :can-manage="can('subscription.manage')" :pending="removeBusy" :hydrated="hydrated" :remove-failure="removeFailure" @remove="removeCard">
          <SubscriptionAutoRenewControl :enabled="data.sub.auto_renew.enabled" :can-manage="can('subscription.manage')" :needs-card="!data.sub.auto_renew.payment_method" :pending="arBusy" :hydrated="hydrated" @change="setAutoRenew" />
          <UAlert v-if="arError" color="error" variant="subtle" :title="t('errors.generic')" />
        </SubscriptionPaymentMethodPanel>
      </SharedRecordSection>
      <SharedRecordSection v-if="deletionPanelShown" id="delete-workspace" variant="panel" :title="t('subscription.deletion.title')" class="ring-error/40" data-testid="delete-workspace">
        <SubscriptionDeleteWorkspacePanel :deletion="data.sub.deletion ?? null" :pending="deletionBusy" :hydrated="hydrated" :error="deletionError" :can-export="canAccess('tenant.export') && rootCompany" @request="changeDeletion('request')" @confirm="changeDeletion('confirm', $event)" @withdraw="changeDeletion('withdraw')" />
      </SharedRecordSection>
    </div>
  </SharedPageState>
</template>
