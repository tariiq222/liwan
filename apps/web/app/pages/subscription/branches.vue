<script setup lang="ts">
import type { Branch } from '@liwan/commercial-contracts'
import { branchRoom, changeRequestTo, refusalCode, refusalKey, safeIdemAction } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t } = useI18n(); const api = useSubscriptionApi(); const { can, canRequest, rootCompany } = useCustomerCapabilities(); const hydrated = useHydrated()
const allowed = computed(() => can('subscription.read'))
// The branches the configuration already covers are the root company's manager's own to add, archive and restore, with no price and no payment;
// a change that would alter what is paid is asked of the sales team. The control plane refuses it anyway (403 `self_change_disabled`).
const canManage = computed(() => can('branches.manage') && can('subscription.manage'))
const { data, error, pending, refresh } = await useAsyncData('subscription:branches', () => api.branches(), { immediate: allowed.value })
definePageMeta({ middleware: 'customer-commercial' })

const room = computed(() => (data.value ? branchRoom(data.value) : 0))
const requestTo = changeRequestTo({ topic: 'branches' })

type BranchChange = { kind: 'archive' | 'restore'; branch: Branch }
const changing = ref<BranchChange | null>(null); const busy = ref(false); const failed = ref<string | null>(null)
const REFUSALS = ['branch_name_taken', 'branch_limit_exceeded', 'branch_not_archived', 'self_change_disabled']
const failureMessage = computed(() => t(refusalKey(failed.value) ?? `subscription.branches.refusals.${failed.value}`))
const needsSales = computed(() => failed.value === 'self_change_disabled' || failed.value === 'branch_limit_exceeded')
const trialBlock = computed(() => failed.value === 'lock_pending' || failed.value === 'trial_ending')
function failureKey(cause: unknown): string {
  const code = refusalCode(cause)
  return code && (REFUSALS.includes(code) || code === 'root_company_required' || code === 'lock_pending' || code === 'trial_ending') ? code : 'failed'
}
function close() { busy.value = false; changing.value = null; failed.value = null }
// One step for the customer: quote the change and place it. The quote is free by the control plane's rule, so nothing is shown or paid.
async function apply() {
  const change = changing.value
  if (!hydrated.value || !canManage.value || busy.value || !change) return
  busy.value = true; failed.value = null
  try {
    const sub = await api.subscription()
    const quote = await api.branchQuote({ subscription_id: sub.id, expected_subscription_revision: sub.revision, add: [], archive: change.kind === 'archive' ? [change.branch.id] : [], restore: change.kind === 'restore' ? [change.branch.id] : [] })
    const action = safeIdemAction(`branch-${change.kind}`, sub.id, sub.revision, change.branch.id)
    const { order } = await api.accept(action, { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision })
    api.done(action)
    await navigateTo({ path: '/subscription/status', query: { order: order.id } })
  } catch (cause) { failed.value = failureKey(cause) } finally { busy.value = false }
}
</script>
<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('subscription.branches.title')" back-to="/subscription">
      <template #actions>
        <UButton v-if="canManage && room > 0" to="/subscription/branches/new" icon="i-lucide-plus" data-shortcut-create :disabled="!hydrated" data-testid="branches-add">{{ t('subscription.branches.add') }}</UButton>
        <UButton v-else-if="canRequest" :to="requestTo" icon="i-lucide-message-square-plus" :disabled="!hydrated" data-testid="branches-request">{{ t('subscription.branches.request') }}</UButton>
      </template>
    </SharedPageHeader>
    <SharedForbiddenState v-if="!allowed" />
    <template v-else>
      <p v-if="!canRequest" class="text-sm text-muted" data-testid="branches-ask">{{ t(rootCompany ? 'subscription.request.askManager' : 'subscription.change.rootCompanyRequired') }}</p>
      <p v-if="data" class="text-sm text-muted" data-testid="branches-room">{{ t('subscription.branches.room', { room, included: data.free_extra_allowed }, data.free_extra_allowed) }}</p>
      <SharedPageState :loading="pending" :error="error" @retry="refresh"><SharedRecordSection v-if="data" variant="list"><SubscriptionBranchSummary :summary="data" :actions="canManage && hydrated && !busy" @archive="changing = { kind: 'archive', branch: $event }; failed = null" @restore="changing = { kind: 'restore', branch: $event }; failed = null" /></SharedRecordSection></SharedPageState>
      <SharedInlineConfirm v-if="changing" :title="t(`subscription.branches.${changing.kind}.title`, { name: changing.branch.name })" :description="t(`subscription.branches.${changing.kind}.description`)" :confirm-label="t(`subscription.branches.${changing.kind}.action`)" :color="changing.kind === 'archive' ? 'error' : 'primary'" :pending="busy" @confirm="apply" @cancel="close">
        <div v-if="failed" class="mt-3 flex flex-wrap items-center gap-2">
          <p class="text-sm text-error" role="alert">{{ failureMessage }}</p>
          <UButton v-if="needsSales" :to="requestTo" size="sm" color="neutral" variant="outline">{{ t('subscription.branches.request') }}</UButton>
          <UButton v-else-if="trialBlock" to="/subscription#trial-end" size="sm" color="neutral" variant="outline">{{ t('subscription.trialEnd.openRecovery') }}</UButton>
        </div>
      </SharedInlineConfirm>
    </template>
    <NuxtPage />
  </SharedSettingsPage>
</template>
