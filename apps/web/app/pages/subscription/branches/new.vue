<script setup lang="ts">
import { payPath } from '@/utils/cardPayment'
import { QUOTE_IS_EXPIRED, refusalCode, refusalKey, safeIdemAction } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t } = useI18n(); const api = useSubscriptionApi(); const { can } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('branches.manage'))
// The quote is free, but placing the order is a purchase: only the root company buys (owner decision 2026-11-29).
const canPurchase = computed(() => can('subscription.manage'))
const { data: sub, error, pending, refresh } = await useAsyncData('subscription:branch-new', () => api.subscription(), { immediate: allowed.value })
const names = ref<string[]>(['']); const quote = ref<any>(null); const busy = ref(false); const failure = ref<unknown>(null); const placed = ref(false)
const failureCode = computed(() => refusalCode(failure.value))
const trialBlock = computed(() => failureCode.value === 'lock_pending' || failureCode.value === 'trial_ending')
const dirty = computed(() => !placed.value && names.value.some(n => n.trim()))
const clean = computed(() => names.value.map(n => n.trim()).filter(Boolean))
const action = computed(() => safeIdemAction('branch', sub.value?.id ?? '', sub.value?.revision ?? 0, clean.value.join('|')))
watch(clean, () => { quote.value = null })
async function review() {
  if (!hydrated.value || !allowed.value || busy.value || !clean.value.length || !sub.value) return
  busy.value = true; failure.value = null
  try { quote.value = await api.branchQuote({ subscription_id: sub.value.id, expected_subscription_revision: sub.value.revision, add: clean.value.map(name => ({ name })), archive: [] }) } catch (c) { failure.value = c } finally { busy.value = false }
}
async function accept() {
  if (!hydrated.value || !allowed.value || !canPurchase.value || busy.value || !quote.value || !sub.value) return
  if (QUOTE_IS_EXPIRED(quote.value)) { quote.value = null; return }
  busy.value = true; failure.value = null
  try {
    const { order } = await api.accept(action.value, { quote_id: quote.value.id, expected_subscription_revision: sub.value.revision })
    placed.value = true
    api.done(action.value)
    // An unpaid order is paid on its own page, which opens the card form; a paid or free one goes straight to its status.
    await navigateTo(order.payment_state === 'awaiting_payment' ? payPath(order.id) : { path: '/subscription/status', query: { order: order.id } })
  } catch (c) { failure.value = c; if ((c as any)?.statusCode === 409) quote.value = null } finally { busy.value = false }
}
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedCreatePanel :title="t('subscription.branches.newTitle')" :description="t('subscription.branches.newDescription')" back-to="/subscription/branches">
    <SharedForbiddenState v-if="!allowed" :description="t('subscription.branches.readOnly')" />
    <SharedPageState v-else :loading="pending" :error="error" @retry="refresh">
      <form class="liwan-form" @submit.prevent="review">
        <div v-for="(_, i) in names" :key="i" class="flex items-end gap-2">
          <UFormField :label="t('subscription.branches.name')" class="flex-1"><UInput v-model="names[i]" maxlength="200" :disabled="!hydrated" /></UFormField>
          <UButton v-if="names.length > 1" color="neutral" variant="ghost" icon="i-lucide-x" :aria-label="t('subscription.branches.remove')" @click="names.splice(i, 1)" />
        </div>
        <UButton type="button" color="neutral" variant="outline" icon="i-lucide-plus" :disabled="!hydrated" @click="names.push('')">{{ t('subscription.branches.addName') }}</UButton>
        <UAlert v-if="failure" color="error" variant="subtle" :title="t(refusalKey(failureCode) ?? 'subscription.change.failed')">
          <template v-if="trialBlock" #actions><UButton to="/subscription#trial-end" size="sm" color="neutral" variant="outline">{{ t('subscription.trialEnd.openRecovery') }}</UButton></template>
        </UAlert>
        <SharedCommercePriceBreakdown :quote="quote" :pending="busy" />
        <UAlert v-if="quote && !canPurchase" color="warning" variant="subtle" :title="t('subscription.change.rootCompanyRequired')" />
        <SharedFormActions>
          <UButton type="submit" :color="quote ? 'neutral' : 'primary'" :variant="quote ? 'outline' : 'solid'" :disabled="!hydrated || busy || !clean.length" :loading="busy && !quote">{{ t('subscription.branches.review') }}</UButton>
          <UButton v-if="quote && canPurchase" type="button" :disabled="busy" :loading="busy" @click="accept">{{ t('subscription.branches.accept') }}</UButton>
        </SharedFormActions>
      </form>
      <SharedUnsavedChanges :dirty="dirty" />
    </SharedPageState>
  </SharedCreatePanel>
</template>
