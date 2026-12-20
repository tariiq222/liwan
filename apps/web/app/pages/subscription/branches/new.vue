<script setup lang="ts">
import { branchChangeAction, branchRefusalKey, changeRequestTo, refusalCode, branchRoom } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t } = useI18n(); const api = useSubscriptionApi(); const { can, canRequest, canManageBranches, rootCompany } = useCustomerCapabilities(); const hydrated = useHydrated()
// Adding a branch to a free place of the agreement is one step: it owes nothing and is placed at once. The root company's manager places it
// (owner decision 2026-11-29); what would change what is paid is asked of the sales team instead.
const allowed = canManageBranches
// A branch session reads the subscription but changes nothing: name the root company instead of a generic refusal.
const rootRequired = computed(() => !allowed.value && can('subscription.read') && !rootCompany.value)
const { data: sub, error, pending, refresh } = await useAsyncData('subscription:branch-new', async () => ({ subscription: await api.subscription(), branches: await api.branches() }), { immediate: allowed.value })
const room = computed(() => (sub.value ? branchRoom(sub.value.branches) : 0))
const names = ref<string[]>(['']); const busy = ref(false); const failure = ref<unknown>(null); const placed = ref(false)
const failureCode = computed(() => refusalCode(failure.value))
const needsSales = computed(() => failureCode.value === 'self_change_disabled')
const dirty = computed(() => !placed.value && names.value.some(n => n.trim()))
const clean = computed(() => names.value.map(n => n.trim()).filter(Boolean))
const failureMessage = computed(() => t(needsSales.value ? 'subscription.branches.refusals.self_change_disabled' : branchRefusalKey(failureCode.value)))
async function create() {
  if (!hydrated.value || !allowed.value || busy.value || !clean.value.length || clean.value.length > room.value || !sub.value) return
  busy.value = true; failure.value = null
  const action = branchChangeAction('add', clean.value.join('|'), sub.value.subscription.revision)
  try {
    const { revision } = await api.subscription()
    const { order } = await api.changeBranches(action, { expected_subscription_revision: revision, add: clean.value.map(name => ({ name })) })
    placed.value = true
    api.done(action)
    await navigateTo({ path: '/subscription/status', query: { order: order.id } })
  } catch (cause) {
    failure.value = cause
    // The same key met a different body: the next try starts a new change.
    if (refusalCode(cause) === 'idempotency_conflict') api.done(action)
  } finally { busy.value = false }
}
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedCreatePanel :title="t('subscription.branches.newTitle')" :description="t('subscription.branches.newDescription')" back-to="/subscription/branches">
    <SharedForbiddenState v-if="!allowed && !rootRequired" :description="t('subscription.request.askManager')" />
    <div v-else-if="rootRequired" class="space-y-3" data-testid="branch-new-root-company-required">
      <UAlert color="warning" variant="subtle" role="status" :title="t('subscription.change.rootCompanyRequired')" />
      <UButton to="/subscription" color="neutral" variant="outline">{{ t('subscription.status.viewSubscription') }}</UButton>
    </div>
    <SharedPageState v-else :loading="pending" :error="error" @retry="refresh">
      <div v-if="room === 0" class="space-y-3" data-testid="branch-new-full">
        <UAlert color="info" variant="subtle" role="status" :title="t('subscription.branches.full')" />
        <UButton v-if="canRequest" :to="changeRequestTo({ topic: 'branches' })" icon="i-lucide-message-square-plus">{{ t('subscription.branches.request') }}</UButton>
      </div>
      <form v-else class="liwan-form" @submit.prevent="create">
        <p class="text-sm text-muted" data-testid="branch-new-room">{{ t('subscription.branches.room', { room, places: sub?.branches.places ?? 0 }, sub?.branches.places ?? 0) }}</p>
        <div v-for="(_, i) in names" :key="i" class="flex items-end gap-2">
          <UFormField :label="t('subscription.branches.name')" class="flex-1"><UInput v-model="names[i]" maxlength="200" :disabled="!hydrated || busy" /></UFormField>
          <UButton v-if="names.length > 1" type="button" color="neutral" variant="ghost" icon="i-lucide-x" :disabled="!hydrated || busy" :aria-label="t('subscription.branches.remove')" @click="names.splice(i, 1)" />
        </div>
        <UButton v-if="names.length < room" type="button" color="neutral" variant="outline" icon="i-lucide-plus" :disabled="!hydrated || busy" @click="names.push('')">{{ t('subscription.branches.addName') }}</UButton>
        <UAlert v-if="failure" color="error" variant="subtle" role="alert" :title="failureMessage">
          <template v-if="needsSales && canRequest" #actions><UButton :to="changeRequestTo({ topic: 'branches' })" size="sm" color="neutral" variant="outline">{{ t('subscription.branches.request') }}</UButton></template>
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
