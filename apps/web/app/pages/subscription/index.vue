<script setup lang="ts">
import { payPath } from '@/utils/cardPayment'
import { dayBefore, FREE_BASE_BADGE, subscriptionStateBadge } from '@/utils/subscription'
import { subscriptionDisplayState } from '@liwan/commercial-contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { deletionErrorKey, formatSubscriptionMoney, hasTrialPreview, orderOutcome, refusalCode, refusalKey, trialBundleNames, trialDaysRemaining, trialEndActions } from '@/utils/subscription'
import { entitledFeaturePrefixes } from '@liwan/commercial-ui/app/utils/entitlementApps'
import { humanizeId } from '@liwan/ui/app/utils/humanizeId'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t, te, locale } = useI18n(); const api = useSubscriptionApi(); const { can, readOnly, rootCompany, vendorSupport } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('subscription.read'))
const { can: canAccess } = useAccess()
const isMissing = (cause: any) => (cause?.statusCode ?? cause?.status ?? cause?.response?.status) === 404
const { data, error, pending, refresh } = await useAsyncData('subscription:overview', async () => {
  // A secondary section that fails is reported as failed, never shown as empty.
  const failed = new Set<'usage' | 'branches' | 'invoices' | 'trial' | 'cards' | 'deletion'>()
  const soft = <T,>(key: 'usage' | 'branches' | 'invoices' | 'trial' | 'cards' | 'deletion', request: Promise<T>) => request.catch((cause: any) => { if (key !== 'trial' || !isMissing(cause)) failed.add(key); return null })
  const [sub, usage, branches, invoices, cards, deletion] = await Promise.all([
    api.subscription().catch((cause: any) => { if (isMissing(cause)) return null; throw cause }),
    soft('usage', api.usage()), soft('branches', api.branches()),
    can('billing.read') ? soft('invoices', api.invoices()) : Promise.resolve(null),
    can('billing.read') ? soft('cards', api.paymentMethods()) : Promise.resolve(null),
    can('tenant.delete') ? soft('deletion', api.deletion()) : Promise.resolve(null),
  ])
  const trial = hasTrialPreview(sub) ? await soft('trial', api.trialEndPreview()) : null
  const bundleNames = trial && (trial.kept.bundle_revision_ids.length || trial.locked_bundle_revision_ids.length)
    ? await api.catalog().then(catalog => trialBundleNames(catalog.bundles), () => ({}))
    : {}
  return { sub, usage, branches, invoices, cards, deletion, trial, bundleNames, failed }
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
// An unpaid trial that lapsed leaves the workspace on the free base: nothing renews and the one next step is to subscribe.
const onFreeBase = computed(() => data.value?.sub?.on_free_base === true && display.value === 'active')
const stateBadge = computed(() => (display.value ? (onFreeBase.value ? FREE_BASE_BADGE : subscriptionStateBadge(display.value)) : null))
// Cancellation can be asked for only while there is an applied subscription still running: a first order that was never
// paid has none.
const requestKinds = computed(() => {
  const sub = data.value?.sub
  const cancellable = sub?.applied && !sub.cancellation && sub.state !== 'cancelled' && !sub.on_free_base
  return cancellable ? ['subscription_change', 'subscription_cancel'] as const : ['subscription_change'] as const
})
const needsAction = computed(() => display.value === 'awaiting_payment' || display.value === 'failed')
const entitlement = computed(() => data.value?.sub?.applied?.entitlement ?? null)
const trialEndsAt = computed(() => data.value?.sub?.trial_ends_at ?? null)
const trialDaysLeft = computed(() => trialDaysRemaining(trialEndsAt.value))
const trialActions = computed(() => trialEndActions(data.value?.trial?.status ?? null, data.value?.sub?.state ?? null, can('subscription.manage')))
const converting = ref(false)
const convertError = ref<string | undefined>()
const retryingTrial = ref(false)
const retryError = ref<string | undefined>()

async function retryTrial() {
  if (!hydrated.value || retryingTrial.value || !trialActions.value.canRetry) return
  retryingTrial.value = true
  retryError.value = undefined
  try {
    const trial = await api.retryTrialEnd()
    if (data.value) data.value = { ...data.value, trial }
    await reload()
  } catch (cause) {
    retryError.value = t(refusalKey(refusalCode(cause)) ?? 'subscription.trialEnd.retryFailed')
  } finally {
    retryingTrial.value = false
  }
}

async function convertTrial() {
  if (!hydrated.value || converting.value || !trialActions.value.canConvert) return
  converting.value = true; convertError.value = undefined
  try {
    const result = await api.convertTrial()
    // A conversion with an invoice to pay opens the pay page; one with nothing due, or still being prepared, reads on the status page.
    if (result.order) { await navigateTo(result.order.payment_state === 'awaiting_payment' ? payPath(result.order.id) : { path: '/subscription/status', query: { order: result.order.id } }); return }
    convertError.value = t('subscription.trial.activationPending')
  } catch (cause: any) { convertError.value = t(refusalKey(refusalCode(cause)) ?? 'subscription.trial.convertFailed') } finally { converting.value = false }
}
const entitledApps = computed(() => entitledFeaturePrefixes(entitlement.value?.features))
const appLabel = (app: string) => (te(`subscription.apps.${app}`) ? t(`subscription.apps.${app}`) : humanizeId(app))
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
const removeBusy = ref(false); const removeFailure = ref<{ cardId: string; reason: 'not_removed' | 'failed' } | null>(null)
// The provider could not delete the card (503): the card is still saved and renewals still charge it.
async function removeCard(cardId: string) {
  const card = data.value?.cards?.items.find(item => item.id === cardId) ?? (data.value?.sub?.auto_renew.payment_method?.id === cardId ? data.value.sub.auto_renew.payment_method : null)
  if (!hydrated.value || removeBusy.value || !can('subscription.manage') || !card) return
  removeBusy.value = true; removeFailure.value = null
  try { await api.removeCard(card.id); await reload() }
  catch (cause: any) { removeFailure.value = { cardId: card.id, reason: (cause?.statusCode ?? cause?.status) === 503 || refusalCode(cause) === 'provider_unavailable' ? 'not_removed' : 'failed' } } finally { removeBusy.value = false }
}
const arBusy = ref(false); const arError = ref<unknown>(null)
async function setAutoRenew(enabled: boolean) {
  if (!hydrated.value || arBusy.value || !can('subscription.manage')) return
  arBusy.value = true; arError.value = null
  try { await api.setAutoRenew(enabled); await reload() } catch (cause) { arError.value = cause } finally { arBusy.value = false }
}
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('subscription.title')">
      <template #actions><UButton v-if="can('subscription.manage') && !trialActions.blocked && !data?.sub?.cancellation" to="/subscription/change" icon="i-lucide-repeat" :disabled="!hydrated" :data-testid="onFreeBase ? 'subscribe-now' : 'change-subscription'">{{ t(onFreeBase ? 'subscription.summary.subscribeNow' : 'subscription.summary.change') }}</UButton></template>
    </SharedPageHeader>
    <SharedForbiddenState v-if="!allowed" />
    <SharedPageState v-else :loading="pending && !data" :error="error" @retry="refresh">
      <SubscriptionSupportNotice v-if="vendorSupport" class="mb-(--liwan-gap-card)" />
      <div v-if="data && !data.sub" class="grid gap-(--liwan-gap-card)">
        <SharedRecordSection variant="panel" :title="t('subscription.summary.plan')">
          <p class="text-sm text-muted">{{ t('subscription.summary.none') }}</p>
          <ShellTeamRequestEntry class="mt-3" :kinds="['app_trial']" />
        </SharedRecordSection>
      </div>
      <div v-else-if="data && data.sub" class="grid gap-(--liwan-gap-card)">
        <UAlert v-if="readOnly && !vendorSupport" color="info" variant="subtle" :title="t('subscription.trialEnd.accountReadOnly')" />
        <SubscriptionTrialEndPanel
          v-if="data.trial"
          :preview="data.trial"
          :bundle-names="data.bundleNames"
          :can-manage-team="canAccess('access.users.read')"
          :can-open-documents="canAccess('documents.items.read')"
          :can-open-storage="canAccess('settings.company.manage')"
          :can-read-branches="allowed"
          :can-read-billing="can('billing.read')"
          :cadence="data.sub.applied?.cadence"
        >
          <template #actions>
            <UButton v-if="trialActions.canRetry" data-testid="trial-retry" size="sm" :disabled="!hydrated || retryingTrial" :loading="retryingTrial" @click="retryTrial">{{ t('subscription.trialEnd.retry') }}</UButton>
            <UButton v-if="trialActions.canConvert" size="sm" color="neutral" variant="outline" :disabled="!hydrated || converting" :loading="converting" @click="convertTrial">{{ t('subscription.trial.convert') }}</UButton>
            <UButton v-if="trialActions.blocked" size="sm" color="neutral" variant="outline" :disabled="!hydrated || retryingTrial" @click="refresh()">{{ t('subscription.trialEnd.refresh') }}</UButton>
          </template>
        </SubscriptionTrialEndPanel>
        <UAlert v-else-if="data.sub.state === 'trialing' && trialDaysLeft !== null" id="trial-end" :color="trialDaysLeft <= 3 ? 'warning' : 'info'" variant="subtle" icon="i-lucide-hourglass"
          :title="t('subscription.trial.daysLeft', { count: trialDaysLeft })"
          :description="`${t('subscription.trial.endsOn', { date: formatDate(trialEndsAt, 'Asia/Riyadh') })}${trialDaysLeft <= 3 ? ' — ' + t('subscription.trial.expiring') : ''}`">
          <template #actions><UButton v-if="trialActions.canConvert" size="sm" color="neutral" variant="outline" :disabled="!hydrated || converting" :loading="converting" @click="convertTrial">{{ t('subscription.trial.convert') }}</UButton></template>
        </UAlert>
        <UAlert v-if="data.failed.has('trial')" color="warning" variant="subtle" :title="t('subscription.trialEnd.previewFailed')">
          <template #actions><UButton size="sm" color="neutral" variant="outline" :disabled="!hydrated" @click="refresh()">{{ t('subscription.trialEnd.refresh') }}</UButton></template>
        </UAlert>
        <UAlert v-if="retryError" color="error" variant="subtle" role="alert" :title="retryError" />
        <UAlert v-if="convertError" color="error" variant="subtle" :title="convertError" />
        <SharedRecordSection
          v-if="data.sub.pending_order || data.sub.target" :variant="needsAction ? 'action' : 'tinted'" data-testid="pending-change"
          :title="t('subscription.summary.pending')" :description="t('subscription.summary.pendingHint')"
        >
          <template v-if="data.sub.pending_order" #actions><UButton size="sm" :color="needsAction ? 'primary' : 'neutral'" :variant="needsAction ? 'solid' : 'outline'" :to="{ path: '/subscription/status', query: { order: data.sub.pending_order.id } }">{{ t('subscription.summary.viewStatus') }}</UButton></template>
        </SharedRecordSection>
        <SharedRecordSection variant="panel" :title="t('subscription.summary.plan')"><template #actions><SharedStatusBadge v-if="display && stateBadge" data-slot="subscription-state" :data-state="onFreeBase ? 'free_base' : display" :tone="stateBadge.tone" :label="t(stateBadge.labelKey)" /></template>
          <p v-if="!data.sub.applied" class="text-sm text-muted">{{ t('subscription.summary.none') }}</p>
          <dl v-else class="divide-y divide-default">
            <SharedPropertyRow :label="t('subscription.summary.cadence')" :value="t(`subscription.cadence.${data.sub.applied.cadence.unit}`, { count: data.sub.applied.cadence.count })" />
            <template v-if="!onFreeBase"><SharedPropertyRow v-if="data.sub.renewal_at" :label="t('subscription.summary.renewal')">{{ formatDate(data.sub.renewal_at) }}</SharedPropertyRow><SharedPropertyRow v-else :label="t('subscription.summary.renewal')" :value="null" /></template>
          </dl>
        </SharedRecordSection>
        <SharedRecordSection variant="panel" :title="t('subscription.summary.services')">
          <p v-if="!entitledApps.length" class="text-sm text-muted">{{ t('subscription.summary.noServices') }}</p>
          <ul v-else class="flex flex-wrap gap-2"><li v-for="app in entitledApps" :key="app"><SharedStatusBadge tone="neutral" variant="subtle" :label="appLabel(app)" /></li></ul>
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
        <SharedRecordSection v-if="data.sub.cancellation || data.sub.cancellable" variant="panel" :title="t('subscription.cancel.title')">
          <SubscriptionCancelPanel :cancellation="data.sub.cancellation ?? null" :cancellable="data.sub.cancellable ?? false" :renewal-on="data.sub.renewal_at" :can-manage="can('subscription.manage')" :vendor-support="vendorSupport"
            :pending="cancelBusy" :hydrated="hydrated" :error="cancelError" @cancel="changeCancellation('cancel', $event)" @resume="changeCancellation('resume')" />
        </SharedRecordSection>
        <ShellTeamRequestEntry :kinds="requestKinds" />
      </div>
      <div v-if="data" class="mt-(--liwan-gap-card) grid gap-(--liwan-gap-card)">
        <SharedRecordSection v-if="can('billing.read') || data.sub" variant="panel" :title="t('subscription.paymentMethod.title')" data-testid="payment-method">
          <UAlert v-if="data.failed.has('cards')" color="warning" variant="subtle" :title="t('subscription.sectionError')"><template #actions><UButton :label="t('app.retry')" :disabled="!hydrated" @click="refresh()" /></template></UAlert>
          <template v-else>
            <SubscriptionPaymentMethodPanel v-for="card in data.cards?.items ?? (data.sub?.auto_renew.payment_method ? [data.sub.auto_renew.payment_method] : [])" :key="card.id" :card="card" :auto-renew="!!data.sub?.auto_renew.enabled && data.sub.auto_renew.payment_method?.id === card.id" :can-manage="can('subscription.manage') && !!data.sub" :pending="removeBusy" :hydrated="hydrated" :remove-failure="removeFailure?.cardId === card.id ? removeFailure.reason : null" @remove="removeCard(card.id)" />
            <SubscriptionPaymentMethodPanel v-if="!(data.cards?.items.length ?? (data.sub?.auto_renew.payment_method ? 1 : 0))" :card="null" :auto-renew="false" />
          </template>
          <SubscriptionAutoRenewControl v-if="data.sub" class="mt-4" :enabled="data.sub.auto_renew.enabled" :can-manage="can('subscription.manage')" :vendor-support="vendorSupport" :needs-card="!data.sub.auto_renew.payment_method" :pending="arBusy" :hydrated="hydrated" @change="setAutoRenew" />
          <UAlert v-if="arError" color="error" variant="subtle" :title="t('errors.generic')" />
        </SharedRecordSection>
        <SharedRecordSection v-if="can('tenant.delete')" id="delete-workspace" variant="panel" :title="t('subscription.deletion.title')" class="ring-error/40" data-testid="delete-workspace">
          <UAlert v-if="data.failed.has('deletion')" color="warning" variant="subtle" :title="t('subscription.sectionError')"><template #actions><UButton :label="t('app.retry')" :disabled="!hydrated" @click="refresh()" /></template></UAlert>
          <SubscriptionDeleteWorkspacePanel v-else :deletion="data.deletion?.deletion ?? null" :pending="deletionBusy" :hydrated="hydrated" :error="deletionError" :can-export="canAccess('tenant.export') && rootCompany" @request="changeDeletion('request')" @confirm="changeDeletion('confirm', $event)" @withdraw="changeDeletion('withdraw')" />
        </SharedRecordSection>
      </div>
    </SharedPageState>
  </SharedSettingsPage>
</template>
