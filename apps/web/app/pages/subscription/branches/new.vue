<script setup lang="ts">
import { changeRequestTo, refusalCode, refusalKey, safeIdemAction, branchRoom } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t } = useI18n(); const api = useSubscriptionApi(); const { can, canRequest } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('branches.manage'))
// Adding the branches the configuration covers is one step: the quote is free and placed at once. The root company's manager places it
// (owner decision 2026-11-29); what would change what is paid is asked of the sales team instead.
const canAdd = computed(() => allowed.value && can('subscription.manage'))
const { data: sub, error, pending, refresh } = await useAsyncData('subscription:branch-new', async () => ({ subscription: await api.subscription(), branches: await api.branches() }), { immediate: allowed.value })
const room = computed(() => (sub.value ? branchRoom(sub.value.branches) : 0))
const names = ref<string[]>(['']); const busy = ref(false); const failure = ref<unknown>(null); const placed = ref(false)
const failureCode = computed(() => refusalCode(failure.value))
const needsSales = computed(() => failureCode.value === 'self_change_disabled' || failureCode.value === 'branch_limit_exceeded')
const trialBlock = computed(() => failureCode.value === 'lock_pending' || failureCode.value === 'trial_ending')
const dirty = computed(() => !placed.value && names.value.some(n => n.trim()))
const clean = computed(() => names.value.map(n => n.trim()).filter(Boolean))
const failureMessage = computed(() => t(needsSales.value ? 'subscription.branches.refusals.self_change_disabled' : refusalKey(failureCode.value) ?? 'subscription.branches.refusals.failed'))
async function create() {
  const current = sub.value
  if (!hydrated.value || !canAdd.value || busy.value || !clean.value.length || clean.value.length > room.value || !current) return
  busy.value = true; failure.value = null
  try {
    const quote = await api.branchQuote({ subscription_id: current.subscription.id, expected_subscription_revision: current.subscription.revision, add: clean.value.map(name => ({ name })), archive: [] })
    const action = safeIdemAction('branch', current.subscription.id, current.subscription.revision, clean.value.join('|'))
    const { order } = await api.accept(action, { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision })
    placed.value = true
    api.done(action)
    await navigateTo({ path: '/subscription/status', query: { order: order.id } })
  } catch (cause) { failure.value = cause } finally { busy.value = false }
}
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedCreatePanel :title="t('subscription.branches.newTitle')" :description="t('subscription.branches.newDescription')" back-to="/subscription/branches">
    <SharedForbiddenState v-if="!allowed" :description="t('subscription.request.askManager')" />
    <SharedPageState v-else :loading="pending" :error="error" @retry="refresh">
      <div v-if="!canAdd" class="space-y-3"><UAlert color="warning" variant="subtle" role="status" :title="t('subscription.change.rootCompanyRequired')" /></div>
      <div v-else-if="room === 0" class="space-y-3" data-testid="branch-new-full">
        <UAlert color="info" variant="subtle" role="status" :title="t('subscription.branches.full')" />
        <UButton v-if="canRequest" :to="changeRequestTo({ topic: 'branches' })" icon="i-lucide-message-square-plus">{{ t('subscription.branches.request') }}</UButton>
      </div>
      <form v-else class="liwan-form" @submit.prevent="create">
        <p class="text-sm text-muted" data-testid="branch-new-room">{{ t('subscription.branches.room', { room, included: sub?.branches.free_extra_allowed ?? 0 }, sub?.branches.free_extra_allowed ?? 0) }}</p>
        <div v-for="(_, i) in names" :key="i" class="flex items-end gap-2">
          <UFormField :label="t('subscription.branches.name')" class="flex-1"><UInput v-model="names[i]" maxlength="200" :disabled="!hydrated || busy" /></UFormField>
          <UButton v-if="names.length > 1" type="button" color="neutral" variant="ghost" icon="i-lucide-x" :disabled="!hydrated || busy" :aria-label="t('subscription.branches.remove')" @click="names.splice(i, 1)" />
        </div>
        <UButton v-if="names.length < room" type="button" color="neutral" variant="outline" icon="i-lucide-plus" :disabled="!hydrated || busy" @click="names.push('')">{{ t('subscription.branches.addName') }}</UButton>
        <UAlert v-if="failure" color="error" variant="subtle" role="alert" :title="failureMessage">
          <template v-if="needsSales && canRequest" #actions><UButton :to="changeRequestTo({ topic: 'branches' })" size="sm" color="neutral" variant="outline">{{ t('subscription.branches.request') }}</UButton></template>
          <template v-else-if="trialBlock" #actions><UButton to="/subscription#trial-end" size="sm" color="neutral" variant="outline">{{ t('subscription.trialEnd.openRecovery') }}</UButton></template>
        </UAlert>
        <SharedFormActions>
          <UButton type="button" color="neutral" variant="outline" to="/subscription/branches" :label="t('app.cancel')" />
          <UButton type="submit" :disabled="!hydrated || busy || !clean.length" :loading="busy" :label="t('subscription.branches.create')" data-testid="branch-new-create" />
        </SharedFormActions>
      </form>
      <SharedUnsavedChanges :dirty="dirty" />
    </SharedPageState>
  </SharedCreatePanel>
</template>
