<script setup lang="ts">
import type { Subscription } from '@liwan/contracts'
import { formatDate, formatDateTime } from '@liwan/ui/app/utils/formatDate'

// The aside of a subscription: who it is for and who sells it, the customer's administrator, the cycle and every
// date that moves it (the first billing day, what is covered, the next renewal and the grace, suspension and end days).
// A date the subscription does not have is not listed.
const props = defineProps<{ subscription: Subscription }>()
const { t } = useI18n()
const DATE_ROWS = [
  ['foundingEnds', 'founding_ends_on'],
  ['coveredUntil', 'covered_until'],
  ['renewal', 'renewal_date'],
  ['graceEnds', 'grace_ends_on'],
  ['suspensionEnds', 'suspension_ends_on'],
  ['endedOn', 'ended_on'],
] as const
const dates = computed(() => DATE_ROWS.flatMap(([key, field]) => props.subscription[field] ? [{ key, value: props.subscription[field] }] : []))
</script>

<template>
  <SharedPropertiesPanel :title="t('subscriptions.record.details')">
    <SharedPropertyRow :label="t('subscriptions.columns.customer')" :value="props.subscription.customer.name" data-testid="subscriptions-customer" />
    <SharedPropertyRow :label="t('subscriptions.record.seller')" :value="props.subscription.seller?.name ?? t('subscriptions.record.noSeller')" />
    <SharedPropertyRow :label="t('subscriptions.record.adminName')" :value="props.subscription.admin.name" />
    <SharedPropertyRow :label="t('subscriptions.record.adminLogin')"><bdi dir="ltr">{{ props.subscription.admin.login }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-if="props.subscription.external_ref" :label="t('subscriptions.record.externalRef')"><bdi dir="ltr">{{ props.subscription.external_ref }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('subscriptions.columns.cycle')" :value="t(`subscriptions.cycle.${props.subscription.cycle}`)" />
    <SharedPropertyRow v-for="date in dates" :key="date.key" :label="t(`subscriptions.dates.${date.key}`)" :data-testid="`subscriptions-date-${date.key}`"><bdi dir="ltr" class="tabular-nums">{{ formatDate(date.value) }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-if="props.subscription.created_at" :label="t('subscriptions.record.createdAt')"><bdi dir="ltr" class="tabular-nums">{{ formatDateTime(props.subscription.created_at) }}</bdi></SharedPropertyRow>
  </SharedPropertiesPanel>
</template>
