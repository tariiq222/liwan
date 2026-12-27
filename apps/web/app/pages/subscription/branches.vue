<script setup lang="ts">
import { payPath } from '@/utils/cardPayment'
import type { Branch, Quote } from '@liwan/commercial-contracts'
import { latestOnly, QUOTE_IS_EXPIRED, refusalCode, refusalKey, safeIdemAction } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t } = useI18n(); const api = useSubscriptionApi(); const { can, vendorSupport } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('subscription.read'))
// Adding and restoring a branch are purchases, and the root company is the only one that buys (owner decision 2026-11-29).
const canPurchase = computed(() => can('subscription.manage'))
const { data, error, pending, refresh } = await useAsyncData('subscription:branches', () => api.branches(), { immediate: allowed.value })
definePageMeta({ middleware: 'customer-commercial' })

// Archiving stops work in a branch (its records stay readable and in reports); restoring brings it back as a priced
// order. The price is quoted when the confirmation opens and shown inside it, so the customer sees the cost first.
type BranchChange = { kind: 'archive' | 'restore'; branch: Branch }
const archiving = ref<BranchChange | null>(null); const quote = ref<Quote | null>(null)
const archiveBusy = ref(false); const archiveFailed = ref<string | null>(null)
const archiveAction = computed(() => safeIdemAction(`branch-${archiving.value?.kind ?? 'archive'}`, quote.value?.subscription_id ?? '', quote.value?.expected_subscription_revision ?? 0, quote.value?.id ?? ''))
// A refused change says why: these branch codes have their text here, `refusalKey` owns the rest; anything else is the generic failure.
const REFUSALS = ['branch_name_taken', 'branch_limit_exceeded', 'branch_not_archived']
const trialBlock = computed(() => archiveFailed.value === 'lock_pending' || archiveFailed.value === 'trial_ending')
const failureMessage = computed(() => t(refusalKey(archiveFailed.value) ?? `subscription.branches.refusals.${archiveFailed.value}`))
function failureKey(cause: unknown): string {
  const code = refusalCode(cause)
  return code && (REFUSALS.includes(code) || refusalKey(code)) ? code : 'failed'
}
// Quotes are asked one after another as the customer picks branches: only the newest answer may fill the confirmation,
// or a late quote for branch A would sit under a confirmation that names branch B.
const quoteTickets = latestOnly()
async function openChange(kind: BranchChange['kind'], branch: Branch) {
  if (!hydrated.value || !can('branches.manage')) return
  const ticket = quoteTickets.next()
  archiving.value = { kind, branch }; quote.value = null; archiveFailed.value = null; archiveBusy.value = true
  try {
    const sub = await api.subscription()
    if (!quoteTickets.isCurrent(ticket)) return
    const answer = await api.branchQuote({ add: [], archive: kind === 'archive' ? [branch.id] : [], restore: kind === 'restore' ? [branch.id] : [] })
    if (!quoteTickets.isCurrent(ticket)) return
    if (answer.subscription_id !== sub.id) throw new Error('Branch quote subscription mismatch')
    quote.value = answer
  } catch (cause) { if (quoteTickets.isCurrent(ticket)) archiveFailed.value = failureKey(cause) } finally { if (quoteTickets.isCurrent(ticket)) archiveBusy.value = false }
}
function closeArchive() { quoteTickets.cancel(); archiveBusy.value = false; archiving.value = null; quote.value = null; archiveFailed.value = null }
async function archiveBranch() {
  if (!hydrated.value || !can('branches.manage') || archiveBusy.value || !archiving.value || !quote.value) return
  if (QUOTE_IS_EXPIRED(quote.value)) { await openChange(archiving.value.kind, archiving.value.branch); return }
  // The confirmation can be closed and reopened for another branch while the order is pending: a late failure must not land there.
  const ticket = quoteTickets.next(); const acceptedQuote = quote.value; const acceptedAction = archiveAction.value
  archiveBusy.value = true; archiveFailed.value = null
  try {
    const { order } = await api.accept(acceptedAction, { quote_id: acceptedQuote.id, expected_subscription_revision: acceptedQuote.expected_subscription_revision })
    api.done(acceptedAction)
    // An unpaid order is paid on its own page, which opens the card form; a paid or free one goes straight to its status.
    await navigateTo(order.payment_state === 'awaiting_payment' ? payPath(order.id) : { path: '/subscription/status', query: { order: order.id } })
  } catch (cause) {
    if (!quoteTickets.isCurrent(ticket)) return
    archiveFailed.value = failureKey(cause); if ((cause as { statusCode?: number })?.statusCode === 409) quote.value = null
  } finally { if (quoteTickets.isCurrent(ticket)) archiveBusy.value = false }
}
</script>
<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('subscription.branches.title')" back-to="/subscription">
      <template #actions><UButton v-if="canPurchase" to="/subscription/branches/new" icon="i-lucide-plus" data-shortcut-create :disabled="!hydrated">{{ t('subscription.branches.add') }}</UButton></template>
    </SharedPageHeader>
    <SharedForbiddenState v-if="!allowed" />
    <template v-else>
      <SubscriptionSupportNotice v-if="vendorSupport" />
      <p v-else-if="!can('branches.manage')" class="text-sm text-muted">{{ t('subscription.branches.readOnly') }}</p>
      <p v-else-if="!canPurchase" class="text-sm text-muted">{{ t('subscription.change.rootCompanyRequired') }}</p>
      <SharedPageState :loading="pending" :error="error" @retry="refresh"><SharedRecordSection v-if="data" variant="list"><SubscriptionBranchSummary :summary="data" :archivable="canPurchase && hydrated && !archiveBusy" @archive="openChange('archive', $event)" @restore="openChange('restore', $event)" /></SharedRecordSection></SharedPageState>
      <SharedInlineConfirm v-if="archiving" :title="t(`subscription.branches.${archiving.kind}.title`, { name: archiving.branch.name })" :description="t(`subscription.branches.${archiving.kind}.description`)" :confirm-label="t(`subscription.branches.${archiving.kind}.action`)" :color="archiving.kind === 'archive' ? 'error' : 'primary'" :pending="archiveBusy" :disabled="!quote" @confirm="archiveBranch" @cancel="closeArchive">
        <SharedCommercePriceBreakdown :quote="quote" :pending="archiveBusy" class="mt-3" />
        <div v-if="archiveFailed" class="mt-3 flex flex-wrap items-center gap-2">
          <p class="text-sm text-error" role="alert">{{ failureMessage }}</p>
          <UButton v-if="trialBlock" to="/subscription#trial-end" size="sm" color="neutral" variant="outline">{{ t('subscription.trialEnd.openRecovery') }}</UButton>
          <UButton v-else type="button" color="neutral" variant="outline" size="sm" :disabled="archiveBusy" @click="openChange(archiving.kind, archiving.branch)">{{ t('subscription.branches.archive.retry') }}</UButton>
        </div>
      </SharedInlineConfirm>
    </template>
    <NuxtPage />
  </SharedSettingsPage>
</template>
