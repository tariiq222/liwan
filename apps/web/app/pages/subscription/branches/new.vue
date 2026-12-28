<script setup lang="ts">
import { BRANCH_NAME_MAX_LENGTH, branchNameSchema, type Quote } from '@liwan/commercial-contracts'
import { payPath } from '@/utils/cardPayment'
import { latestOnly, QUOTE_IS_EXPIRED, refusalCode, refusalKey, safeIdemAction } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t } = useI18n(); const api = useSubscriptionApi(); const { can, vendorSupport } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('branches.manage'))
// The quote is free, but placing the order is a purchase: only the root company buys (owner decision 2026-11-29).
const canPurchase = computed(() => can('subscription.manage'))
const { data: sub, error, pending, refresh } = await useAsyncData('subscription:branch-new', () => api.subscription(), { immediate: allowed.value })
const names = ref<string[]>(['']); const quote = ref<Quote | null>(null); const quoting = ref(false); const accepting = ref(false); const busy = computed(() => quoting.value || accepting.value); const failure = ref<unknown>(null); const placed = ref(false)
const failureCode = computed(() => refusalCode(failure.value))
// The taken name is one the customer typed here, so the text differs from the restore refusal, which names the other branch.
const BRANCH_REFUSALS: Record<string, string> = { branch_name_taken: 'subscription.branches.refusals.new_name_taken', branch_limit_exceeded: 'subscription.branches.refusals.branch_limit_exceeded' }
const failureMessage = computed(() => t(refusalKey(failureCode.value) ?? BRANCH_REFUSALS[failureCode.value ?? ''] ?? 'subscription.change.failed'))
const trialBlock = computed(() => failureCode.value === 'lock_pending' || failureCode.value === 'trial_ending')
const dirty = computed(() => !placed.value && names.value.some(n => n.trim()))
const clean = computed(() => names.value.map(n => n.trim()).filter(Boolean))
const valid = computed(() => clean.value.length > 0 && clean.value.every(n => branchNameSchema.safeParse(n).success))
const action = computed(() => safeIdemAction('branch', quote.value?.subscription_id ?? '', quote.value?.expected_subscription_revision ?? 0, quote.value?.id ?? ''))
const quoteTickets = latestOnly()
watch(clean, () => { quoteTickets.cancel(); quote.value = null }, { flush: 'sync' })
onBeforeUnmount(() => quoteTickets.cancel())
async function review() {
  if (!hydrated.value || !allowed.value || busy.value || !valid.value || !sub.value) return
  const ticket = quoteTickets.next(); const subscriptionId = sub.value.id
  quoting.value = true; quote.value = null; failure.value = null
  try {
    const answer = await api.branchQuote({ add: clean.value.map(name => ({ name })), archive: [], restore: [] })
    if (!quoteTickets.isCurrent(ticket)) return
    if (answer.subscription_id !== subscriptionId || sub.value?.id !== subscriptionId) throw new Error('Branch quote subscription mismatch')
    quote.value = answer
  } catch (c) { if (quoteTickets.isCurrent(ticket)) failure.value = c } finally { quoting.value = false }
}
async function accept() {
  if (!hydrated.value || !allowed.value || !canPurchase.value || busy.value || !quote.value || !sub.value) return
  if (QUOTE_IS_EXPIRED(quote.value)) { quote.value = null; return }
  const acceptedQuote = quote.value; const acceptedAction = action.value
  accepting.value = true; failure.value = null
  try {
    const { order } = await api.accept(acceptedAction, { quote_id: acceptedQuote.id, expected_subscription_revision: acceptedQuote.expected_subscription_revision })
    placed.value = true
    api.done(acceptedAction)
    // An unpaid order is paid on its own page, which opens the card form; a paid or free one goes straight to its status.
    await navigateTo(order.payment_state === 'awaiting_payment' ? payPath(order.id) : { path: '/subscription/status', query: { order: order.id } })
  } catch (c) { failure.value = c; if ((c as any)?.statusCode === 409) quote.value = null } finally { accepting.value = false }
}
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedActionModal size="md" :title="t('subscription.branches.newTitle')" :description="vendorSupport ? undefined : t('subscription.branches.newDescription')" back-to="/subscription/branches">
    <SubscriptionSupportNotice v-if="vendorSupport" />
    <SharedForbiddenState v-else-if="!allowed" :description="t('subscription.branches.readOnly')" />
    <SharedPageState v-else :loading="pending" :error="error" @retry="refresh">
      <form class="liwan-form" @submit.prevent="review">
        <UAlert v-if="!canPurchase" color="warning" variant="subtle" role="status" :title="t('subscription.change.rootCompanyRequired')" />
        <div v-for="(_, i) in names" :key="i" class="flex items-end gap-2">
          <UFormField :label="t('subscription.branches.name')" class="flex-1"><UInput v-model="names[i]" :maxlength="BRANCH_NAME_MAX_LENGTH" :disabled="!hydrated || busy" /></UFormField>
          <UButton v-if="names.length > 1" type="button" color="neutral" variant="ghost" icon="i-lucide-x" :disabled="!hydrated || busy" :aria-label="t('subscription.branches.remove')" @click="names.splice(i, 1)" />
        </div>
        <UButton type="button" color="neutral" variant="outline" icon="i-lucide-plus" :disabled="!hydrated || busy" @click="names.push('')">{{ t('subscription.branches.addName') }}</UButton>
        <UAlert v-if="failure" color="error" variant="subtle" :title="failureMessage">
          <template v-if="trialBlock" #actions><UButton to="/subscription#trial-end" size="sm" color="neutral" variant="outline">{{ t('subscription.trialEnd.openRecovery') }}</UButton></template>
        </UAlert>
        <SharedCommercePriceBreakdown v-if="quote || quoting" :quote="quote" :pending="quoting" />
        <SharedFormActions>
          <UButton type="submit" :color="quote ? 'neutral' : 'primary'" :variant="quote ? 'outline' : 'solid'" :disabled="!hydrated || busy || !valid" :loading="quoting">{{ t('subscription.branches.review') }}</UButton>
          <UButton v-if="quote && canPurchase" type="button" :disabled="!hydrated || busy" :loading="accepting" @click="accept">{{ t('subscription.branches.accept') }}</UButton>
        </SharedFormActions>
      </form>
      <SharedUnsavedChanges :dirty="dirty" />
    </SharedPageState>
  </SharedActionModal>
</template>
