<script setup lang="ts">
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { STATUS_COLOR } from '@liwan/ui/app/utils/statusTone'
import { owningListBack } from '@/utils/recordListOrigin'
import { ApiError } from '@/composables/useApi'
import SubscriptionsCharges from '@/components/subscriptions/SubscriptionsCharges.vue'
import SubscriptionsContract from '@/components/subscriptions/SubscriptionsContract.vue'
import SubscriptionsCyclePanel from '@/components/subscriptions/SubscriptionsCyclePanel.vue'
import SubscriptionsDelivery from '@/components/subscriptions/SubscriptionsDelivery.vue'
import SubscriptionsDetails from '@/components/subscriptions/SubscriptionsDetails.vue'
import SubscriptionsLinesEditPanel from '@/components/subscriptions/SubscriptionsLinesEditPanel.vue'
import SubscriptionsLinesPanel from '@/components/subscriptions/SubscriptionsLinesPanel.vue'
import SubscriptionsLog from '@/components/subscriptions/SubscriptionsLog.vue'
import SubscriptionsReasonPanel from '@/components/subscriptions/SubscriptionsReasonPanel.vue'
import { subscriptionActions, type SubscriptionAction } from '@/composables/subscriptions/subscriptionsActions'
import { SUBSCRIPTION_STATUS_TONE } from '@/composables/subscriptions/subscriptionsStatus'
import { useSubscription } from '@/composables/subscriptions/useSubscriptions'

// One subscription. The buttons are the moves the legal-actions table allows in its status, for the capabilities the caller
// holds; a move the server still refuses (a fact only it sees) answers its reason in the panel the move opened. Every move
// asks for a reason where the server needs one, and ending says it is final.
const route = useRoute()
const sourcePaths = useRecordListPaths(['/subscriptions'])
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const isRecord = computed(() => route.path.replace(/\/+$/, '') === `/subscriptions/${route.params.id}`)
const editTo = computed(() => ({ path: `/subscriptions/${id.value}/edit`, query: { returnTo: route.fullPath } }))
const canEditFounding = computed(() => can('subscriptions.manage') && subscription.value && subscription.value.status !== 'ended' && subscription.value.delivery_state !== 'delivered')
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const query = useSubscription(computed(() => validId.value && isRecord.value ? id.value : null))
const subscription = computed(() => query.data.value)
// Invalid ids have no record to load and use the same not-found state as an unknown positive id.
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))

const available = computed(() => subscription.value ? subscriptionActions(subscription.value, can) : null)
// One panel at a time; it closes when the move stops being offered (the record changed under it).
const open = ref<SubscriptionAction | null>(null)
const toggle = (action: SubscriptionAction) => { open.value = open.value === action ? null : action }
watch(available, (now) => { if (open.value && !now?.[open.value]) open.value = null })
watch(id, () => { open.value = null })

const primary = computed<SubscriptionAction | null>(() => available.value?.activate ? 'activate' : available.value?.cover ? 'cover' : null)
const ACTION_ICONS = {
  foundingEnd: 'i-lucide-calendar-clock', stopRenewal: 'i-lucide-circle-pause', resumeRenewal: 'i-lucide-circle-play', cycle: 'i-lucide-repeat',
  lines: 'i-lucide-list-plus', activate: 'i-lucide-circle-check', cover: 'i-lucide-hand-coins', end: 'i-lucide-circle-x',
} as const satisfies Record<SubscriptionAction, `i-lucide-${string}`>
const menuOrder = ['foundingEnd', 'lines', 'cycle', 'stopRenewal', 'resumeRenewal'] as const
const secondaryActions = computed<RowAction[]>(() => {
  const now = available.value
  if (!now) return []
  const items: RowAction[] = menuOrder.filter(action => now[action]).map(action => ({ label: t(`subscriptions.actions.${action}`), icon: ACTION_ICONS[action], onSelect: () => toggle(action) }))
  if (now.end) items.push({ label: t('subscriptions.actions.end'), icon: ACTION_ICONS.end, destructive: true, onSelect: () => toggle('end') })
  return items
})

const headerTags = computed<PageHeaderTag[]>(() => {
  const current = subscription.value
  if (!current) return []
  const tags: PageHeaderTag[] = [{ label: t(`subscriptions.status.${current.status}`), tone: STATUS_COLOR[SUBSCRIPTION_STATUS_TONE[current.status]] }]
  if (current.overdue) tags.push({ label: t('subscriptions.overdue'), tone: STATUS_COLOR.warning })
  if (current.renewal_stopped) tags.push({ label: t('subscriptions.renewalStopped'), kind: 'category', icon: 'i-lucide-circle-pause' })
  return tags
})
</script>

<template>
  <NuxtPage v-if="!isRecord" />
  <SharedRecordPage
    v-else
    :keep-content="!!subscription"
    :title="subscription?.reference || t('subscriptions.recordTitle')"
    :tags="headerTags"
    :back-to="backTo"
    :loading="query.isLoading.value"
    :error="pageError"
    @retry="query.refetch"
  >
    <template v-if="subscription" #actions>
      <UButton v-if="canEditFounding" :to="editTo" color="neutral" variant="outline" icon="i-lucide-pencil" :label="t('subscriptions.foundingEdit.title')" data-testid="subscriptions-edit-founding" />
      <UButton
        v-if="primary"
        color="primary"
        variant="solid"
        :icon="ACTION_ICONS[primary]"
        :label="t(`subscriptions.actions.${primary}`)"
        :disabled="!hydrated"
        :data-testid="`subscriptions-${primary}`"
        @click="toggle(primary)"
      />
      <SharedRowActions v-if="secondaryActions.length" :actions="secondaryActions" :label="t('app.actions')" :disabled="!hydrated" />
    </template>
    <SubscriptionsReasonPanel v-if="subscription && open && open !== 'cycle' && open !== 'lines'" :key="open" :subscription="subscription" :kind="open" @done="open = null" @cancel="open = null" />
    <SubscriptionsCyclePanel v-else-if="subscription && open === 'cycle'" :subscription="subscription" @done="open = null" @cancel="open = null" />
    <SubscriptionsLinesEditPanel v-else-if="subscription && open === 'lines'" :subscription="subscription" @done="open = null" @cancel="open = null" />
    <SubscriptionsLinesPanel v-if="subscription" :subscription="subscription" />
    <SubscriptionsCharges v-if="subscription" :subscription="subscription" />
    <SubscriptionsLog v-if="subscription" :subscription-id="subscription.id" />
    <template v-if="subscription" #aside>
      <SubscriptionsDetails :subscription="subscription" />
      <SubscriptionsContract :subscription-id="subscription.id" />
      <SubscriptionsDelivery :subscription="subscription" />
    </template>
  </SharedRecordPage>
</template>
