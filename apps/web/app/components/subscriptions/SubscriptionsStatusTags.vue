<script setup lang="ts">
import type { SubscriptionSummary } from '@liwan/contracts'
import { SUBSCRIPTION_STATUS_TONE } from '@/composables/subscriptions/subscriptionsStatus'

// The status of a subscription as badges: where it stands, then the two facts a seller acts on at a glance, an overdue
// payment and a stopped renewal. The list rows and the record's aside read it the same way.
const props = defineProps<{ subscription: Pick<SubscriptionSummary, 'status' | 'overdue' | 'renewal_stopped'> }>()
const { t } = useI18n()
</script>

<template>
  <span class="flex flex-wrap items-center gap-1">
    <SharedStatusBadge :tone="SUBSCRIPTION_STATUS_TONE[props.subscription.status]" :label="t(`subscriptions.status.${props.subscription.status}`)" size="sm" data-testid="subscriptions-status" />
    <SharedStatusBadge v-if="props.subscription.overdue" tone="warning" :label="t('subscriptions.overdue')" size="sm" data-testid="subscriptions-overdue" />
    <SharedStatusBadge v-if="props.subscription.renewal_stopped" tone="neutral" :label="t('subscriptions.renewalStopped')" size="sm" data-testid="subscriptions-renewal-stopped" />
  </span>
</template>
