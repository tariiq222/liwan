<script setup lang="ts">
import { formatBusinessDate, formatBusinessDateTime } from '@/utils/vendorTime'
import { deletionWithdrawable, isDeletionShown, isWorkspaceRetiring } from '@/utils/vendorDeletion'
import { invoiceStatusBadge } from '@liwan/commercial-ui/app/utils/commercialBadges'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { commercialErrorKey } from '@/utils/vendorCommercial'
import { adminLoginErrorKey, cancellationErrorKey, cardActionErrorKey, deletionErrorKey, renewalErrorKey, branchSummaryText, customersReturnTo, isNotAvailable, subscriptionDisplayState } from '@/utils/vendorSubscriptions'
import { useVendorSubscriptions } from '@/composables/useVendorSubscriptions'
import { useVendorCommercial } from '@/composables/useVendorCommercial'
import { useCopyLink } from '@/composables/useCopyLink'
import { attentionTab } from '@/utils/vendorAttention'
import { ownerOnlyAccess } from '@/utils/ownerOnly'
import { entitledSelections } from '@/utils/vendorEntitlement'
import { customerDisplayBadge, operationStatusBadge } from '@/utils/vendorBadges'
import type { StatusBadgeEntry } from '@liwan/ui/app/utils/statusBadge'
import { CUSTOMER_TABS, clientTab, clientTabItems, type ClientTab } from '@/utils/vendorClients'
definePageMeta({ capability: 'vendor.read' })
const { t, locale } = useI18n(); const route = useRoute(); const { can } = useVendorContext(); const api = useVendorSubscriptions()
const id = computed(() => String(route.params.id))
const isChild = computed(() => /\/(?:change\/?$|terms\/)/.test(route.path))
const backTo = computed(() => customersReturnTo(route.query.returnTo))
const { data: customer, error, pending, refresh } = await useAsyncData(() => `vendor:customer:${id.value}`, async () => {
  // A child page (change, terms) loads what it needs itself and shows nothing of this page: no request until the operator is back (the watch below).
  if (isChild.value) return null
  const c = await api.customer(id.value)
  if (!c) throw createError({ statusCode: 404, statusMessage: 'not_found' })
  return c
})
const hydrated = useHydrated()
const canInvoices = computed(() => can('vendor.invoices.read'))
const canAudit = computed(() => can('vendor.audit.read'))
const offeredTabs = computed(() => CUSTOMER_TABS.filter(key => key !== 'invoices' || canInvoices.value))
const tab = computed(() => clientTab(route.query.tab, offeredTabs.value))
const tabs = computed(() => clientTabItems(offeredTabs.value, tab.value, route, key => t(`vendor.clientTabs.${key}`), 'customer-tab'))
const operationsDirty = ref(false)
const sub = computed(() => customer.value?.subscription ?? null)
const subId = computed(() => sub.value?.id)
async function soft<T>(fn: () => Promise<T>): Promise<{ value: T | null; unavailable: boolean; failed: boolean }> {
  try { return { value: await fn(), unavailable: false, failed: false } } catch (e) { return { value: null, unavailable: isNotAvailable(e), failed: !isNotAvailable(e) } }
}
const { data: extra, refresh: refreshExtra } = await useAsyncData(() => `vendor:customer-extra:${id.value}`, async () => {
  if (isChild.value) return null
  const s = subId.value
  const [full, branches, usage, invoices, plans, releases, attention] = await Promise.all([
    s ? soft(() => api.subscription(s)) : Promise.resolve({ value: null, unavailable: false, failed: false }),
    s ? soft(() => api.branches(s)) : Promise.resolve({ value: null, unavailable: false, failed: false }),
    s ? soft(() => api.usage(s)) : Promise.resolve({ value: null, unavailable: false, failed: false }),
    canInvoices.value ? soft(() => api.listInvoices({ customer_id: id.value, limit: 10 })) : Promise.resolve({ value: null, unavailable: false, failed: false }),
    soft(() => useVendorCommercial().listPlans({ limit: 200, customer_id: id.value })),
    soft(() => useVendorCommercial().releases()),
    soft(() => api.attention(id.value)),
  ])
  return { full, branches, usage, invoices, plans, releases, attention, loadedAt: new Date() }
}, { watch: [subId] })
const view = computed(() => extra.value?.full.value ?? sub.value)
const planNameOf = (planRevisionId: string | undefined) => extra.value?.plans.value?.items.find(p => p.id === planRevisionId)?.name
// Before the first activation only the order's target carries the plan: show it with its pending state.
const pendingPlanName = computed(() => (view.value?.pending_order ? planNameOf(view.value.target?.plan_revision_id) : undefined))
const planName = computed(() => planNameOf(view.value?.applied?.plan_revision_id) ?? (pendingPlanName.value ? t('vendor.customers.pendingPlan', { plan: pendingPlanName.value }) : undefined))
const release = computed(() => extra.value?.releases.value?.find(r => r.id === view.value?.applied?.entitlement.catalog_release_id) ?? null)
const selections = computed(() => entitledSelections(release.value, view.value?.applied?.entitlement.features))
const branchText = computed(() => (extra.value?.branches.value ? branchSummaryText(extra.value.branches.value) : null))
const invoices = computed(() => extra.value?.invoices.value?.items ?? [])
// What needs the vendor for this customer, on the tab each item is resolved on: its reason and action are the overview's.
// The day counts are taken at the moment the data was read, so a page left open does not show them stale after a refresh.
const now = computed(() => extra.value?.loadedAt ?? new Date())
const tabAttention = computed(() => (extra.value?.attention.value?.items ?? []).filter(item => attentionTab(item) === tab.value))
// Undefined while the invoices are not offered or could not be read: the summary then leaves the tile out.
const glanceInvoices = computed(() => (canInvoices.value && extra.value?.invoices.value ? invoices.value : undefined))
// The subscription's own state; a vendor suspension is a second badge beside it, never a replacement.
const display = computed(() => (view.value ? subscriptionDisplayState({ ...view.value, vendor_suspended: false }) : null))
const selfTo = computed(() => ({ query: { returnTo: backTo.value } }))
const termsTo = computed(() => ({ path: `/customers/${encodeURIComponent(id.value)}/terms/new`, ...selfTo.value }))
const changeTo = computed(() => ({ path: `/customers/${encodeURIComponent(id.value)}/change`, ...selfTo.value }))
const tabTo = (key: ClientTab) => ({ path: route.path, query: { ...route.query, tab: key === 'summary' ? undefined : key } })

// The workspace of this customer (none without one): its state heads the page and feeds the summary.
const tenantId = computed(() => customer.value?.tenant_id ?? '')
const hasWorkspace = computed(() => Boolean(tenantId.value))
const { data: tenant, error: tenantError, pending: tenantPending, refresh: refreshTenant } = await useVendorTenant(tenantId)
const { data: recentOperations, error: recentError, refresh: refreshRecent } = await useTenantRecentOperations(tenantId)
const workspaceUnreadable = computed(() => hasWorkspace.value && Boolean(tenantError.value || recentError.value || progress.error))
const UNKNOWN_WORKSPACE_BADGE: StatusBadgeEntry = { tone: 'neutral', labelKey: 'vendor.customers.workspaceUnknown' }
const workspaceStatus = computed(() => progress.provisioning?.status ?? tenant.value?.status)
const workspaceBadge = computed(() => {
  if (!hasWorkspace.value) return null
  if (workspaceStatus.value) return operationStatusBadge(workspaceStatus.value)
  return workspaceUnreadable.value ? UNKNOWN_WORKSPACE_BADGE : operationStatusBadge('registered')
})
const retryWorkspaceState = () => Promise.all([refreshTenant(), refreshRecent(), progress.refreshNow()])
const operationFailed = computed(() => Boolean(recentOperations.value?.some(op => op.status === 'failed' || op.status === 'needs_intervention')))
const termsAccess = computed(() => ownerOnlyAccess('customTerms', can))
const canTerms = computed(() => termsAccess.value === 'granted')
const canStartTrial = computed(() => can('vendor.subscriptions.manage') && (hasWorkspace.value || can('vendor.tenants.manage')) && !view.value?.applied && !view.value?.pending_order)
// A first paid order needs no subscription yet: the change page places it, and its fulfilment provisions the workspace like a trial does.
const canStartFirst = computed(() => can('vendor.subscriptions.manage') && !view.value && (hasWorkspace.value || can('vendor.tenants.manage')))
const canChange = computed(() => can('vendor.subscriptions.manage') && Boolean(view.value) && !view.value?.pending_order)
// A transfer sales recorded for this order's invoice waits for finance: the order can be neither cancelled nor paid by link meanwhile (the control plane refuses both with 409 transfer_review_pending).
const orderUnderReview = computed(() => {
  const orderId = view.value?.pending_order?.id
  return Boolean(orderId && invoices.value.some(invoice => invoice.order_id === orderId && invoice.transfer_review?.state === 'pending'))
})
const cancelOpen = ref(false)
const cancelReason = ref('')
const cancelBusy = ref(false)
const cancelFailure = ref<string | undefined>()
const canCancel = computed(() => can('vendor.subscriptions.manage') && !error.value && !extra.value?.full.failed && !extra.value?.full.unavailable && !orderUnderReview.value && view.value?.pending_order?.payment_state === 'awaiting_payment' && view.value.pending_order.fulfillment_state === 'not_started' && view.value.pending_order.kind !== 'renewal')
// When a transfer goes under review the cancellation is no longer offered: the open form and its typed reason go, so no invisible draft stays dirty.
// (A failed refresh also hides the form but keeps the draft on purpose: the reason is not lost to a transient error.)
watch(orderUnderReview, under => { if (under) { cancelOpen.value = false; cancelReason.value = '' } })
const validCancelReason = computed(() => cancelReason.value.trim().length >= 3 && cancelReason.value.trim().length <= 1000)
const canInvite = computed(() => can('vendor.subscriptions.manage') && Boolean(customer.value?.tenant_id) && Boolean(view.value?.applied))
const inviteBusy = ref(false)
const inviteQueued = ref(false)
const inviteFailure = ref<string | undefined>()
async function resendInvitation() {
  if (!hydrated.value || inviteBusy.value || !canInvite.value) return
  inviteBusy.value = true; inviteQueued.value = false; inviteFailure.value = undefined
  try { await api.resendInvitation(id.value); inviteQueued.value = true }
  catch (cause) { inviteFailure.value = t(commercialErrorKey(cause)) }
  finally { inviteBusy.value = false }
}
// The address on record receives every control-plane mail for the workspace (invitation, billing, trial, cancellation and deletion notices).
// Changing it needs a reason and a fresh passkey confirmation; it never changes an account inside the workspace.
const canChangeAdminLogin = computed(() => can('vendor.subscriptions.manage') && Boolean(customer.value?.tenant_id) && !error.value && !workspaceRetiring.value)
const adminLoginOpen = ref(false)
const adminLoginValue = ref('')
const adminLoginReason = ref('')
const adminLoginBusy = ref(false)
const adminLoginFailure = ref<string | undefined>()
const adminLoginChanged = ref(false)
const adminLoginShared = ref(0)
const adminLoginRefusal = ref<string | undefined>()
const validAdminLogin = computed(() => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(adminLoginValue.value.trim()) && adminLoginValue.value.trim().length <= 100)
const validAdminLoginReason = computed(() => adminLoginReason.value.trim().length >= 3 && adminLoginReason.value.trim().length <= 1000)
function closeAdminLogin() { adminLoginOpen.value = false; adminLoginValue.value = ''; adminLoginReason.value = ''; adminLoginFailure.value = undefined; adminLoginShared.value = 0; adminLoginRefusal.value = undefined }
// Before confirming, ask the server (it writes nothing) whether the workspace can change at all and whether the address is already used by another customer.
async function checkAdminLogin() {
  adminLoginShared.value = 0; adminLoginRefusal.value = undefined
  if (!hydrated.value || !validAdminLogin.value) return
  try { adminLoginShared.value = (await api.previewAdminLogin(id.value, adminLoginValue.value)).preview.other_customers_with_address }
  catch (cause) { adminLoginRefusal.value = t(adminLoginErrorKey(cause)) }
}
async function changeAdminLogin() {
  if (!hydrated.value || adminLoginBusy.value || !canChangeAdminLogin.value || !validAdminLogin.value || !validAdminLoginReason.value) return
  adminLoginBusy.value = true; adminLoginFailure.value = undefined
  try {
    await api.changeAdminLogin(id.value, { admin_login: adminLoginValue.value, reason: adminLoginReason.value })
    adminLoginChanged.value = true
    closeAdminLogin()
    await refresh()
  } catch (cause) { adminLoginFailure.value = t(adminLoginErrorKey(cause)) } finally { adminLoginBusy.value = false }
}
// A hosted-payment link the vendor sends to the customer: reuses the order's live payment attempt (owner decision 2026-10-29).
const canPayLink = computed(() => can('vendor.billing.manage') && !orderUnderReview.value && view.value?.pending_order?.payment_state === 'awaiting_payment')
const payLinkBusy = ref(false)
const payLink = ref<string | null>(null)
const payLinkFailure = ref<string | undefined>()
const copier = useCopyLink()
async function createPayLink() {
  const order = view.value?.pending_order
  if (!hydrated.value || payLinkBusy.value || !canPayLink.value || !order) return
  payLinkBusy.value = true; payLinkFailure.value = undefined
  try {
    const attempt = await api.createPaymentAttempt(order.id)
    payLink.value = attempt.redirect_url
    if (!attempt.redirect_url) payLinkFailure.value = t('vendor.customers.payLink.failed')
  } catch (cause) { payLink.value = null; payLinkFailure.value = t(commercialErrorKey(cause)) } finally { payLinkBusy.value = false }
}
// Suspending stops the workspace's users now; resuming lets them back in. Both need a reason and a fresh passkey confirmation (the API asks).
const suspensionAction = ref<'suspend' | 'resume' | null>(null)
const suspensionReason = ref('')
const suspensionBusy = ref(false)
const suspensionFailure = ref<string | undefined>()
const canSuspend = computed(() => can('vendor.subscriptions.manage') && !error.value && Boolean(view.value) && view.value?.state !== 'pending' && !view.value?.vendor_suspended)
const canResume = computed(() => can('vendor.subscriptions.manage') && !error.value && view.value?.vendor_suspended === true)
// Ending now needs an applied subscription that has not ended; a workspace being deleted takes no vendor action.
const canCancelNow = computed(() => can('vendor.subscriptions.manage') && !error.value && !workspaceRetiring.value && Boolean(view.value?.applied) && view.value?.state !== 'cancelled')
const validSuspensionReason = computed(() => suspensionReason.value.trim().length >= 3 && suspensionReason.value.trim().length <= 1000)
function closeSuspension() { suspensionAction.value = null; suspensionReason.value = ''; suspensionFailure.value = undefined }
async function changeSuspension() {
  const action = suspensionAction.value
  if (!hydrated.value || suspensionBusy.value || !action || !view.value || !validSuspensionReason.value) return
  suspensionBusy.value = true; suspensionFailure.value = undefined
  try {
    if (action === 'suspend') await api.suspendSubscription(view.value.id, suspensionReason.value)
    else await api.resumeSubscription(view.value.id, suspensionReason.value)
    closeSuspension()
    await refreshCancellationState()
  } catch (cause) { suspensionFailure.value = t(commercialErrorKey(cause)) } finally { suspensionBusy.value = false }
}
// Cancelling the renewal on the customer's behalf keeps the paid period; the customer can resume before the renewal date. Both need a reason and a fresh passkey confirmation.
const renewalAction = ref<'cancel' | 'resume' | null>(null)
const renewalReason = ref('')
const renewalBusy = ref(false)
const renewalFailure = ref<string | undefined>()
const canChangeRenewal = computed(() => can('vendor.subscriptions.manage') && !error.value && !workspaceRetiring.value && Boolean(view.value?.cancellation || view.value?.cancellable))
const validRenewalReason = computed(() => renewalReason.value.trim().length >= 3 && renewalReason.value.trim().length <= 1000)
function closeRenewal() { renewalAction.value = null; renewalReason.value = ''; renewalFailure.value = undefined }
async function changeRenewal() {
  const action = renewalAction.value
  if (!hydrated.value || renewalBusy.value || !action || !view.value || !validRenewalReason.value) return
  renewalBusy.value = true; renewalFailure.value = undefined
  try {
    if (action === 'cancel') await api.cancelRenewal(view.value.id, renewalReason.value)
    else await api.resumeRenewal(view.value.id, renewalReason.value)
    closeRenewal()
    await refreshCancellationState()
  } catch (cause) { renewalFailure.value = t(renewalErrorKey(cause)) } finally { renewalBusy.value = false }
}
// The saved card: removing it (deleted at the provider first) or only stopping automatic renewal. Both need a reason and a fresh passkey confirmation.
const cardAction = ref<'remove' | 'disableAutoRenew' | null>(null)
const cardReason = ref('')
const cardBusy = ref(false)
const cardFailure = ref<string | undefined>()
const savedCard = computed(() => view.value?.auto_renew.payment_method ?? null)
const canChangeCard = computed(() => can('vendor.subscriptions.manage') && !error.value && Boolean(savedCard.value))
const validCardReason = computed(() => cardReason.value.trim().length >= 3 && cardReason.value.trim().length <= 1000)
function closeCardAction() { cardAction.value = null; cardReason.value = ''; cardFailure.value = undefined }
async function changeCard() {
  const action = cardAction.value
  const card = savedCard.value
  if (!hydrated.value || cardBusy.value || !action || !view.value || !card || !validCardReason.value) return
  cardBusy.value = true; cardFailure.value = undefined
  try {
    if (action === 'remove') await api.removePaymentMethod(view.value.id, card.id, cardReason.value)
    else await api.disableAutoRenew(view.value.id, cardReason.value)
    closeCardAction()
    await refreshCancellationState()
  } catch (cause) { cardFailure.value = t(cardActionErrorKey(cause)) } finally { cardBusy.value = false }
}
// The customer's own workspace-deletion request: the console shows its dates and what happened to the renewal, and withdraws it on the customer's behalf with a reason and a fresh passkey confirmation. It cannot ask for or confirm one.
const { data: deletionRun, refresh: refreshDeletion } = await useAsyncData(() => `vendor:customer-deletion:${id.value}`, async () => (isChild.value ? null : (await soft(() => api.tenantDeletionRun(id.value))).value?.run ?? null))
const deletion = computed(() => (isDeletionShown(deletionRun.value?.request) ? deletionRun.value!.request : null))
const workspaceDeleted = computed(() => deletion.value?.state === 'deleted' || tenant.value?.status === 'deleted')
// Once access has stopped the control plane refuses every vendor action on the customer, so the console stops offering them.
const workspaceRetiring = computed(() => isWorkspaceRetiring(deletion.value) || tenant.value?.status === 'deleted')
// The only owner of the provisioning poll: the summary and the workspace tab need it, the other tabs, the child pages and a workspace being deleted do not.
// Declared here, after `workspaceRetiring`: the poll reads it as soon as it is created.
const progress = useWorkspaceProvisioning(tenantId, () => !isChild.value && !workspaceRetiring.value && (tab.value === 'summary' || tab.value === 'workspace'))
const workspaceDeletedText = computed(() => t('vendor.customers.deletion.workspaceDeleted', { date: formatBusinessDate(deletion.value?.deleted_at ?? '') }))
const deletionWithdrawOpen = ref(false)
const deletionReason = ref('')
const deletionBusy = ref(false)
const deletionFailure = ref<string | undefined>()
const canWithdrawDeletion = computed(() => can('vendor.subscriptions.manage') && !error.value && deletion.value !== null && deletionWithdrawable(deletion.value))
const validDeletionReason = computed(() => deletionReason.value.trim().length >= 3 && deletionReason.value.trim().length <= 1000)
function closeDeletion() { deletionWithdrawOpen.value = false; deletionReason.value = ''; deletionFailure.value = undefined }
async function withdrawDeletion() {
  if (!hydrated.value || deletionBusy.value || !canWithdrawDeletion.value || !validDeletionReason.value) return
  deletionBusy.value = true; deletionFailure.value = undefined
  try {
    await api.withdrawTenantDeletion(id.value, deletionReason.value)
    closeDeletion()
    await refreshDeletion()
  } catch (cause) { deletionFailure.value = t(deletionErrorKey(cause)) } finally { deletionBusy.value = false }
}
const deletionMessage = computed(() => deletion.value && t(`vendor.customers.deletion.${deletion.value.state}`, {
  requested: formatBusinessDate(deletion.value.requested_at), confirmed: formatBusinessDate(deletion.value.confirmed_at ?? ''), due: formatBusinessDate(deletion.value.due_at ?? ''),
  hold: formatBusinessDateTime(deletion.value.hold_until ?? ''), deleting: formatBusinessDateTime(deletion.value.deleting_at ?? ''), deleted: formatBusinessDate(deletion.value.deleted_at ?? ''),
}))
const deletionRenewal = computed(() => {
  const request = deletion.value
  if (!request?.renewal_outcome) return null
  return t(`vendor.customers.deletion.renewal.${request.renewal_outcome}`, { reason: request.renewal_refusal ? t(`vendor.customers.deletion.refusals.${request.renewal_refusal}`) : '' })
})
// The child pages leave this page mounted: its data loads when the operator comes back from one.
watch(isChild, child => { if (!child) void Promise.all([refresh(), refreshExtra(), refreshDeletion()]) })
async function refreshCancellationState() {
  await refresh()
  await refreshExtra()
}
async function cancelPendingOrder() {
  const order = view.value?.pending_order
  if (!hydrated.value || cancelBusy.value || !canCancel.value || !order || !validCancelReason.value) return
  cancelBusy.value = true; cancelFailure.value = undefined
  try {
    await api.cancelOrder(order.id, cancelReason.value.trim())
    cancelReason.value = ''; cancelOpen.value = false
  } catch (cause) {
    cancelFailure.value = t(cancellationErrorKey(cause))
  } finally {
    try { await refreshCancellationState() } finally { cancelBusy.value = false }
  }
}
</script>
<template>
  <NuxtPage v-if="isChild" />

    <SharedRecordPage v-else :title="customer?.name ?? t('vendor.customers.details')" :back-to="backTo" :loading="pending" :error="error" @retry="refresh">
      <template #actions>
        <UButton v-if="customer && progress.loginUrl" :to="progress.loginUrl" external target="_blank" rel="noopener noreferrer" icon="i-lucide-external-link">{{ t('vendor.customers.openWorkspace') }}</UButton>
      </template>
      <template v-if="customer" #summary>
        <div class="flex flex-wrap items-center gap-x-5 gap-y-2" data-testid="customer-badges">
          <span class="inline-flex items-center gap-2">
            <span class="text-sm text-muted">{{ t('vendor.customers.sections.subscription') }}</span>
            <SharedStatusBadge v-if="display" :tone="customerDisplayBadge(display).tone" :label="t(customerDisplayBadge(display).labelKey)" />
            <SharedStatusBadge v-else tone="neutral" variant="outline" :label="t('vendor.customers.noSubscription')" />
            <SharedStatusBadge v-if="view?.vendor_suspended" tone="destructive" :label="t('vendor.customers.sub.vendorSuspended')" data-testid="vendor-suspension-badge" />
          </span>
          <span class="inline-flex items-center gap-2">
            <span class="text-sm text-muted">{{ t('vendor.customers.sections.workspace') }}</span>
            <SharedStatusBadge v-if="workspaceBadge" :tone="workspaceBadge.tone" :label="t(workspaceBadge.labelKey)" />
            <SharedStatusBadge v-else tone="neutral" variant="outline" :label="t('vendor.customers.noWorkspace')" />
          </span>
          <span v-if="workspaceDeleted" class="text-sm text-muted" data-testid="workspace-deleted-summary">{{ workspaceDeletedText }}</span>
          <SharedStatusBadge v-if="customer.commercial_setup_required" tone="warning" icon="i-lucide-triangle-alert" :label="t('vendor.customers.setupRequired')" />
        </div>
      </template>
      <template #tabs><SharedRouteTabs :items="tabs" :ariaLabel="t('vendor.clientTabs.label')" /></template>

      <div v-if="customer" class="space-y-(--liwan-gap-section)">
        <section v-if="tabAttention.length" aria-labelledby="customer-attention-title" class="space-y-3" data-testid="customer-attention">
          <h2 id="customer-attention-title" class="text-lg font-semibold">{{ t('vendor.today.attentionTitle') }}</h2>
          <VendorAttentionList :items="tabAttention" :now="now" />
        </section>
        <template v-if="tab === 'summary'">
          <UAlert v-if="customer.commercial_setup_required" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('vendor.customers.setupRequired')" :description="t('vendor.customers.setupHint')" />
          <VendorCustomerGlance :setup-required="customer.commercial_setup_required" :subscription="view" :plan-name="planNameOf(view?.applied?.plan_revision_id) ?? pendingPlanName" :plan-pending="!view?.applied && Boolean(pendingPlanName)" :invoices="glanceInvoices" :has-workspace="hasWorkspace" :workspace-badge="workspaceBadge" :provisioning-failed="progress.failed" :operation-failed="operationFailed" :workspace-unreadable="workspaceUnreadable" :invoices-offered="canInvoices" :login-url="progress.loginUrl" :tab-to="tabTo" @retry="retryWorkspaceState" />
          <p v-if="customer.signup_acceptance" class="text-sm text-muted" data-testid="signup-acceptance">
            {{ t('vendor.customers.signupAcceptance', { version: customer.signup_acceptance.terms_version, date: formatBusinessDate(customer.signup_acceptance.accepted_at) }) }}
          </p>
        </template>

        <template v-else-if="tab === 'subscription'">
          <VendorOwnerOnlyHint v-if="view && termsAccess === 'partial'" action="customTerms" />
          <SharedRecordSection :title="t('vendor.customers.sections.subscription')">
            <template v-if="view" #actions>
              <UButton v-if="canTerms" :to="termsTo" color="neutral" variant="outline" size="sm" icon="i-lucide-sliders-horizontal">{{ t('vendor.customers.customizeTerms') }}</UButton>
              <UButton v-if="can('vendor.subscriptions.manage')" :to="canChange ? changeTo : undefined" :disabled="!canChange" size="sm" icon="i-lucide-repeat">{{ t('vendor.customers.changeSubscription') }}</UButton>
            </template>
            <div v-if="!view" class="flex flex-wrap items-center gap-3">
              <p class="text-sm text-muted">{{ t('vendor.customers.noSubscription') }}</p>
              <UButton v-if="canStartFirst" :to="changeTo" size="sm" icon="i-lucide-credit-card" data-testid="start-first-subscription">{{ t('vendor.customers.firstSubscription') }}</UButton>
            </div>
            <VendorSubscriptionSummary v-else :subscription="view" :plan-name="planName">
              <template v-if="canChangeCard" #card-actions>
                <div class="space-y-3" data-testid="card-actions">
                  <UAlert v-if="cardFailure" color="error" variant="subtle" role="alert" :title="cardFailure" />
                  <SharedInlineConfirm v-if="cardAction" :title="t(`vendor.customers.cardActions.${cardAction}Title`)" :description="t(`vendor.customers.cardActions.${cardAction}Hint`)" :confirm-label="t(`vendor.customers.cardActions.${cardAction}`)" color="error" :pending="cardBusy" :disabled="!hydrated || cardBusy || !validCardReason" @confirm="changeCard" @cancel="closeCardAction">
                    <UFormField :label="t('vendor.customers.cardActions.reason')" required class="mt-3"><UTextarea v-model="cardReason" :maxlength="1000" :disabled="!hydrated || cardBusy" class="w-full" /></UFormField>
                  </SharedInlineConfirm>
                  <div v-else class="flex flex-wrap gap-2">
                    <UButton v-if="view.auto_renew.enabled" color="neutral" variant="outline" size="sm" icon="i-lucide-repeat-2" :disabled="!hydrated" data-testid="disable-auto-renew" @click="cardAction = 'disableAutoRenew'">{{ t('vendor.customers.cardActions.disableAutoRenew') }}</UButton>
                    <UButton color="error" variant="outline" size="sm" icon="i-lucide-credit-card" :disabled="!hydrated" data-testid="remove-card" @click="cardAction = 'remove'">{{ t('vendor.customers.cardActions.remove') }}</UButton>
                  </div>
                </div>
              </template>
              <template #order-actions>
                <div v-if="canPayLink" class="mb-3 space-y-2" data-testid="pay-link">
                  <UButton color="neutral" variant="outline" size="sm" icon="i-lucide-link" :disabled="!hydrated || payLinkBusy" :loading="payLinkBusy" @click="createPayLink">{{ t('vendor.customers.payLink.create') }}</UButton>
                  <div v-if="payLink" class="flex flex-wrap items-center gap-2">
                    <UInput :model-value="payLink" readonly dir="ltr" class="min-w-0 flex-1" :aria-label="t('vendor.customers.payLink.label')" />
                    <UButton color="neutral" variant="outline" size="sm" icon="i-lucide-copy" @click="copier.copy(payLink)">{{ t('vendor.customers.payLink.copy') }}</UButton>
                    <span v-if="copier.outcomeFor(payLink)" role="status" class="text-sm text-muted">{{ t(copier.outcomeFor(payLink) === 'copied' ? 'vendor.customers.payLink.copied' : 'vendor.customers.payLink.copyFailed') }}</span>
                  </div>
                  <p v-if="payLinkFailure" role="alert" class="text-sm text-error" data-testid="pay-link-failure">{{ payLinkFailure }}</p>
                </div>
                <template v-if="canCancel">
                  <SharedInlineConfirm v-if="cancelOpen" :title="t('vendor.customers.cancelOrder.title')" :description="t('vendor.customers.cancelOrder.description')" :confirm-label="t('vendor.customers.cancelOrder.action')" :pending="cancelBusy" :disabled="!hydrated || cancelBusy || !validCancelReason" @confirm="cancelPendingOrder" @cancel="cancelOpen = false; cancelReason = ''; cancelFailure = undefined">
                    <UFormField :label="t('vendor.customers.cancelOrder.reason')" required class="mt-3"><UTextarea v-model="cancelReason" :maxlength="1000" :disabled="!hydrated || cancelBusy" class="w-full" /></UFormField>
                  </SharedInlineConfirm>
                  <UButton v-else color="error" variant="outline" size="sm" :disabled="!hydrated || cancelBusy" @click="cancelOpen = true">{{ t('vendor.customers.cancelOrder.action') }}</UButton>
                </template>
              </template>
            </VendorSubscriptionSummary>
            <VendorTrialStartPanel v-if="canStartTrial" :customer-id="id" :plans="extra?.plans.value?.items ?? []" class="mt-4" @done="async () => { await refresh(); await refreshExtra() }" />
            <div v-if="canSuspend || canResume" class="mt-4 space-y-3" data-testid="suspension-actions">
              <UAlert v-if="view?.vendor_suspended" color="warning" variant="subtle" icon="i-lucide-pause-circle" :title="t('vendor.customers.suspension.suspendedNotice')" />
              <UAlert v-if="suspensionFailure" color="error" variant="subtle" role="alert" :title="suspensionFailure" />
              <SharedInlineConfirm v-if="suspensionAction" :title="t(`vendor.customers.suspension.${suspensionAction}Title`)" :description="t(`vendor.customers.suspension.${suspensionAction}Hint`)" :confirm-label="t(`vendor.customers.suspension.${suspensionAction}`)" :color="suspensionAction === 'suspend' ? 'error' : 'primary'" :pending="suspensionBusy" :disabled="!hydrated || suspensionBusy || !validSuspensionReason" @confirm="changeSuspension" @cancel="closeSuspension">
                <UFormField :label="t('vendor.customers.suspension.reason')" required class="mt-3"><UTextarea v-model="suspensionReason" :maxlength="1000" :disabled="!hydrated || suspensionBusy" class="w-full" /></UFormField>
              </SharedInlineConfirm>
              <UButton v-else-if="canSuspend" color="error" variant="outline" size="sm" icon="i-lucide-pause" :disabled="!hydrated" data-testid="suspend-subscription" @click="suspensionAction = 'suspend'">{{ t('vendor.customers.suspension.suspend') }}</UButton>
              <UButton v-else color="neutral" variant="outline" size="sm" icon="i-lucide-play" :disabled="!hydrated" data-testid="resume-subscription" @click="suspensionAction = 'resume'">{{ t('vendor.customers.suspension.resume') }}</UButton>
            </div>
            <div v-if="view?.cancellation || canChangeRenewal" class="mt-4 space-y-3" data-testid="renewal-actions">
              <UAlert v-if="view?.cancellation" color="warning" variant="subtle" icon="i-lucide-calendar-x" :title="t('vendor.customers.renewalCancel.endsNotice', { date: formatBusinessDate(view.cancellation.effective_on), by: t(`vendor.customers.renewalCancel.by.${view.cancellation.requested_by}`), requested: formatBusinessDate(view.cancellation.requested_at) })" />
              <UAlert v-if="renewalFailure" color="error" variant="subtle" role="alert" :title="renewalFailure" />
              <template v-if="canChangeRenewal">
                <SharedInlineConfirm v-if="renewalAction" :title="t(`vendor.customers.renewalCancel.${renewalAction}Title`)" :description="t(`vendor.customers.renewalCancel.${renewalAction}Hint`)" :confirm-label="t(`vendor.customers.renewalCancel.${renewalAction}`)" :color="renewalAction === 'cancel' ? 'error' : 'primary'" :pending="renewalBusy" :disabled="!hydrated || renewalBusy || !validRenewalReason" @confirm="changeRenewal" @cancel="closeRenewal">
                  <UFormField :label="t('vendor.customers.renewalCancel.reason')" required class="mt-3"><UTextarea v-model="renewalReason" :maxlength="1000" :disabled="!hydrated || renewalBusy" class="w-full" /></UFormField>
                </SharedInlineConfirm>
                <UButton v-else-if="view?.cancellation" color="neutral" variant="outline" size="sm" icon="i-lucide-rotate-ccw" :disabled="!hydrated" data-testid="resume-renewal" @click="renewalAction = 'resume'">{{ t('vendor.customers.renewalCancel.resume') }}</UButton>
                <UButton v-else color="error" variant="outline" size="sm" icon="i-lucide-calendar-x" :disabled="!hydrated" data-testid="cancel-renewal" @click="renewalAction = 'cancel'">{{ t('vendor.customers.renewalCancel.cancel') }}</UButton>
              </template>
            </div>
            <div v-if="deletion" class="mt-4 space-y-3" data-testid="deletion-request">
              <UAlert :color="deletion.state === 'requested' || deletion.state === 'confirmed' ? 'warning' : 'error'" variant="subtle" icon="i-lucide-trash-2" :title="deletionMessage ?? undefined" :description="deletionRenewal ?? undefined" />
              <VendorDeletionRunPanel v-if="deletionRun" :run="deletionRun" />
              <UAlert v-if="deletionFailure" color="error" variant="subtle" role="alert" :title="deletionFailure" />
              <template v-if="canWithdrawDeletion">
                <SharedInlineConfirm v-if="deletionWithdrawOpen" :title="t('vendor.customers.deletion.withdrawTitle')" :description="t('vendor.customers.deletion.withdrawHint')" :confirm-label="t('vendor.customers.deletion.withdraw')" color="primary" :pending="deletionBusy" :disabled="!hydrated || deletionBusy || !validDeletionReason" @confirm="withdrawDeletion" @cancel="closeDeletion">
                  <UFormField :label="t('vendor.customers.deletion.reason')" required class="mt-3"><UTextarea v-model="deletionReason" :maxlength="1000" :disabled="!hydrated || deletionBusy" class="w-full" /></UFormField>
                </SharedInlineConfirm>
                <UButton v-else color="neutral" variant="outline" size="sm" icon="i-lucide-rotate-ccw" :disabled="!hydrated" data-testid="withdraw-deletion" @click="deletionWithdrawOpen = true">{{ t('vendor.customers.deletion.withdraw') }}</UButton>
              </template>
            </div>
            <VendorTrialPanel v-if="view && (view.state === 'trialing' || view.trial_reopenable || view.used_period_unpaid || (view.trial_ends_at && ['suspended', 'cancelled'].includes(view.state)))" :subscription="view" class="mt-4" @done="async () => { await refresh(); await refreshExtra() }" />
            <VendorCancelNowPanel v-if="view && canCancelNow" :subscription="view" :invoices="glanceInvoices" class="mt-4" @done="async () => { await refresh(); await refreshExtra() }" />
            <p v-if="view?.pending_order && can('vendor.subscriptions.manage')" class="mt-3 text-sm text-muted">{{ t('vendor.customers.changeBlocked') }}</p>
            <UAlert v-if="cancelFailure" class="mt-3" color="error" variant="subtle" :title="cancelFailure" />
            <UAlert v-if="extra?.full.failed" class="mt-3" color="error" variant="subtle" :title="t('vendor.customers.cancelOrder.refreshFailed')"><template #actions><UButton color="neutral" variant="outline" :disabled="!hydrated || cancelBusy" @click="refreshCancellationState">{{ t('app.retry') }}</UButton></template></UAlert>
          </SharedRecordSection>
          <div v-if="view" class="grid items-start gap-(--liwan-gap-card) lg:grid-cols-2">
            <SharedRecordSection v-if="view.applied" variant="panel" :title="t('vendor.customers.sections.services')">
              <VendorEntitlementSummary :release="release" :selections="selections" include-core />
            </SharedRecordSection>
            <SharedRecordSection variant="panel" :title="t('vendor.customers.sections.branches')">
              <p v-if="extra?.branches.unavailable" class="text-sm text-muted">{{ t('vendor.customers.sectionUnavailable') }}</p>
              <dl v-else-if="branchText" class="grid grid-cols-2 gap-4 tabular-nums" data-testid="branch-summary">
                <div><dt class="text-sm text-muted">{{ t('vendor.customers.branchesHq') }}</dt><dd class="font-semibold">{{ t('vendor.customers.included') }}</dd></div>
                <div><dt class="text-sm text-muted">{{ t('vendor.customers.branchesFree') }}</dt><dd class="font-semibold">{{ branchText.freeUsed }} / {{ branchText.freeAllowed }}</dd></div>
                <div><dt class="text-sm text-muted">{{ t('vendor.customers.branchesPaid') }}</dt><dd class="font-semibold">{{ branchText.paid }}</dd></div>
                <div><dt class="text-sm text-muted">{{ t('vendor.customers.branchesLimit') }}</dt><dd class="font-semibold">{{ branchText.limit === null ? t('vendor.pricing.limit.unlimited') : branchText.limit }}</dd></div>
              </dl>
              <p v-else class="text-sm text-muted">{{ t('vendor.customers.usage.none') }}</p>
            </SharedRecordSection>
          </div>
          <SharedRecordSection v-if="view" variant="panel" :title="t('vendor.customers.sections.usage')">
            <p v-if="extra?.usage.unavailable" class="text-sm text-muted">{{ t('vendor.customers.sectionUnavailable') }}</p>
            <VendorUsageMeters v-else :usage="extra?.usage.value" />
          </SharedRecordSection>
          <details v-if="view" class="text-sm"><summary class="cursor-pointer text-muted">{{ t('vendor.customers.technical') }}</summary>
            <dl class="mt-3 space-y-2"><div><dt>{{ t('vendor.customers.techSubscription') }}</dt><dd class="break-all" dir="ltr">{{ view.id }}</dd></div><div><dt>{{ t('vendor.customers.techRevision') }}</dt><dd dir="ltr">{{ view.revision }}</dd></div><div v-if="view.applied"><dt>{{ t('vendor.customers.techDigest') }}</dt><dd class="break-all" dir="ltr">{{ view.applied.entitlement.digest }}</dd></div></dl>
          </details>
        </template>

        <SharedRecordSection v-else-if="tab === 'invoices'" variant="panel" :title="t('vendor.customers.sections.invoices')">
          <template v-if="invoices.length" #actions><UButton :to="{ path: '/invoices', query: { customer_id: id } }" color="neutral" variant="outline" size="sm">{{ t('vendor.customers.allInvoices') }}</UButton></template>
          <p v-if="extra?.invoices.unavailable" class="text-sm text-muted">{{ t('vendor.customers.sectionUnavailable') }}</p>
          <p v-else-if="!invoices.length" class="text-sm text-muted">{{ t('vendor.invoices.empty') }}</p>
          <ul v-else class="divide-y divide-default">
            <li v-for="i in invoices" :key="i.id" class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-3" data-testid="customer-invoice">
              <div class="min-w-0">
                <NuxtLink :to="{ path: `/invoices/${encodeURIComponent(i.id)}`, query: { returnTo: route.fullPath } }" class="font-medium hover:underline">{{ i.number ?? t('vendor.invoices.draftNumber') }}</NuxtLink>
                <p class="text-xs text-muted">{{ t(`vendor.invoices.kind.${i.kind}`) }} · <bdi dir="ltr" class="tabular-nums">{{ formatBusinessDate(i.period_start) }} → {{ formatBusinessDate(i.period_end) }}</bdi></p>
              </div>
              <div class="flex items-center gap-3">
                <bdi dir="ltr" class="font-semibold tabular-nums">{{ formatCommercialMoney(i.total, locale) }}</bdi>
                <SharedStatusBadge :tone="invoiceStatusBadge(i.status, 'vendor.invoices.status').tone" :label="t(invoiceStatusBadge(i.status, 'vendor.invoices.status').labelKey)" />
              </div>
            </li>
          </ul>
        </SharedRecordSection>

        <template v-else-if="tab === 'workspace' || tab === 'operations'">
          <SharedEmptyState v-if="!customer.tenant_id" :title="t('vendor.customers.noWorkspaceYet')" :description="t('vendor.customers.noWorkspaceHint')" />
          <SharedEmptyState v-else-if="workspaceDeleted" :title="workspaceDeletedText" data-testid="workspace-deleted" />
          <SharedPageState v-else-if="tab === 'workspace'" :loading="tenantPending && !tenant" :error="tenantError" @retry="refreshTenant">
            <div v-if="tenant" class="space-y-(--liwan-gap-section)">
              <VendorTenantProperties :tenant="tenant" :progress="progress" hide-open />
              <VendorWorkspacePanel :tenant="tenant" :progress="progress" />
              <SharedRecordSection variant="panel" :title="t('vendor.customers.adminLogin.title')" :description="t('vendor.customers.adminLogin.hint')">
                <template v-if="canChangeAdminLogin && !adminLoginOpen" #actions>
                  <UButton color="neutral" variant="outline" size="sm" icon="i-lucide-pencil" data-testid="change-admin-login" :disabled="!hydrated" @click="adminLoginOpen = true">{{ t('vendor.customers.adminLogin.change') }}</UButton>
                </template>
                <p class="text-sm" data-testid="admin-login-value"><bdi dir="ltr" class="font-semibold">{{ customer.admin_login ?? t('vendor.customers.adminLogin.none') }}</bdi></p>
                <SharedInlineConfirm v-if="adminLoginOpen" class="mt-3" :title="t('vendor.customers.adminLogin.changeTitle')" :description="t('vendor.customers.adminLogin.consequence')" :confirm-label="t('vendor.customers.adminLogin.confirm')" color="primary" :pending="adminLoginBusy" :disabled="!hydrated || adminLoginBusy || !validAdminLogin || !validAdminLoginReason || Boolean(adminLoginRefusal)" @confirm="changeAdminLogin" @cancel="closeAdminLogin">
                  <UFormField :label="t('vendor.customers.adminLogin.newAddress')" required class="mt-3"><UInput v-model="adminLoginValue" type="email" dir="ltr" :maxlength="100" :disabled="!hydrated || adminLoginBusy" class="w-full" @blur="checkAdminLogin" /></UFormField>
                  <UFormField :label="t('vendor.customers.adminLogin.reason')" required class="mt-3"><UTextarea v-model="adminLoginReason" :maxlength="1000" :disabled="!hydrated || adminLoginBusy" class="w-full" /></UFormField>
                </SharedInlineConfirm>
                <UAlert v-if="adminLoginOpen && adminLoginRefusal" class="mt-3" color="error" variant="subtle" role="alert" data-testid="admin-login-refusal" :title="adminLoginRefusal" />
                <UAlert v-if="adminLoginOpen && adminLoginShared > 0" class="mt-3" color="warning" variant="subtle" icon="i-lucide-triangle-alert" data-testid="admin-login-shared" :title="t('vendor.customers.adminLogin.shared', { count: adminLoginShared })" />
                <UAlert v-if="adminLoginFailure" class="mt-3" color="error" variant="subtle" role="alert" :title="adminLoginFailure" />
                <p v-if="adminLoginChanged" role="status" class="mt-3 text-sm text-muted" data-testid="admin-login-result">{{ t('vendor.customers.adminLogin.changed') }}</p>
              </SharedRecordSection>
              <SharedRecordSection v-if="canInvite" variant="panel" :title="t('vendor.customers.resendInvitation')" :description="t('vendor.customers.resendInvitationHint')">
                <template #actions>
                  <UButton color="neutral" variant="outline" size="sm" icon="i-lucide-mail" data-testid="resend-invitation" :disabled="!hydrated || inviteBusy" :loading="inviteBusy" @click="resendInvitation">{{ t('vendor.customers.resendInvitation') }}</UButton>
                </template>
                <p v-if="inviteQueued" role="status" class="text-sm text-muted">{{ t('vendor.customers.invitationQueued') }}</p>
                <p v-else-if="inviteFailure" role="alert" class="text-sm text-error">{{ inviteFailure }}</p>
              </SharedRecordSection>
            </div>
          </SharedPageState>
          <VendorTenantOperationsPanel v-else v-model:dirty="operationsDirty" :tenant-id="customer.tenant_id" />
        </template>

        <template v-else>
          <VendorOwnerOnlyHint v-if="view && termsAccess === 'partial'" action="customTerms" />
          <SharedRecordSection variant="panel" :title="t('vendor.customers.sections.terms')">
            <template v-if="view && canTerms" #actions><UButton :to="termsTo" color="neutral" variant="outline" size="sm" icon="i-lucide-sliders-horizontal">{{ t('vendor.customers.customizeTerms') }}</UButton></template>
            <p v-if="view?.applied?.terms_revision_id" class="text-sm">{{ t('vendor.customers.terms.active') }}</p>
            <p v-else class="text-sm text-muted">{{ t('vendor.customers.terms.noneActive') }}</p>
            <p class="mt-2 text-sm text-muted">{{ t('vendor.customers.terms.isolation') }}</p>
          </SharedRecordSection>
          <SharedRecordSection v-if="view" variant="panel" :title="t('vendor.customers.history.title')" :description="t('vendor.customers.history.hint')">
            <VendorSubscriptionTimeline :subscription="view" :plan-name="planNameOf" />
          </SharedRecordSection>
          <VendorProcessLog v-if="canInvoices" :customer-id="id" />
          <SharedRecordSection v-if="canAudit" variant="panel" :title="t('vendor.customers.sections.audit')" :description="t('vendor.customers.history.whoHint')">
            <UButton :to="{ path: '/audit', query: { customer_id: id } }" color="neutral" variant="outline" icon="i-lucide-scroll-text">{{ t('vendor.customers.openAudit') }}</UButton>
          </SharedRecordSection>
        </template>
      </div>
</SharedRecordPage>
  <SharedUnsavedChanges v-if="!isChild" :dirty="Boolean(cancelReason.trim()) || Boolean(suspensionReason.trim()) || Boolean(deletionReason.trim()) || Boolean(adminLoginReason.trim()) || Boolean(adminLoginValue.trim()) || Boolean(renewalReason.trim()) || Boolean(cardReason.trim()) || operationsDirty" guard-route-updates />
</template>
