<script setup lang="ts">
import type { Subscription } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { deliveryReasonLabel, SUBSCRIPTION_DELIVERY_TONE } from '@/composables/subscriptions/subscriptionsStatus'

// Where the customer's workspace stands (the delivery state the delivery side reported, the reason while it is held or failed, the chosen address until the
// workspace exists and the link to it after) and whether a payment would be refunded today, with the reason the server gives. A failed
// delivery says since when, and since when a refund is owed. Usage is what the workspace last reported, line by line; a limit
// of zero is one never reported.
const props = defineProps<{ subscription: Pick<Subscription, 'delivery_state' | 'delivery_reason' | 'workspace_url' | 'workspace_slug' | 'refund' | 'usage_reported_at' | 'delivery_failed_at' | 'refund_due_at' | 'lines'> }>()
const { t } = useI18n()
// A link is shown only when it is an https address: the delivery side reports one, and anything else is plain text.
const workspaceLink = computed(() => props.subscription.workspace_url?.startsWith('https://') ? props.subscription.workspace_url : null)
const refundHeld = computed(() => props.subscription.refund.reason === 'founding_execution_held')
const reason = computed(() => props.subscription.delivery_reason ? deliveryReasonLabel(t, props.subscription.delivery_reason) : null)
</script>

<template>
  <SharedPropertiesPanel :title="t('subscriptions.record.delivery')" data-testid="subscriptions-delivery">
    <UAlert v-if="props.subscription.refund_due_at" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t(refundHeld ? 'subscriptions.delivery.refundDueHeld' : 'subscriptions.delivery.refundDue', { date: formatDateTime(props.subscription.refund_due_at) })" data-testid="subscriptions-refund-due" />
    <SharedPropertyRow :label="t('subscriptions.delivery.state')">
      <SharedStatusBadge :tone="SUBSCRIPTION_DELIVERY_TONE[props.subscription.delivery_state]" :label="t(`subscriptions.delivery.${props.subscription.delivery_state}`)" size="sm" data-testid="subscriptions-delivery-state" />
    </SharedPropertyRow>
    <SharedPropertyRow v-if="props.subscription.delivery_failed_at" :label="t('subscriptions.delivery.failedSince')" data-testid="subscriptions-delivery-failed-since"><bdi dir="ltr" class="tabular-nums">{{ formatDateTime(props.subscription.delivery_failed_at) }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-if="reason" :label="t('subscriptions.delivery.reason')" :value="reason" data-testid="subscriptions-delivery-reason" />
    <SharedPropertyRow v-if="props.subscription.workspace_slug && !props.subscription.workspace_url" :label="t('subscriptions.delivery.address')" data-testid="subscriptions-workspace-slug"><bdi dir="ltr">{{ props.subscription.workspace_slug }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-if="props.subscription.workspace_url" :label="t('subscriptions.delivery.workspace')">
      <a v-if="workspaceLink" :href="workspaceLink" target="_blank" rel="noopener noreferrer" class="text-primary hover:underline" dir="ltr">{{ workspaceLink }}</a>
      <bdi v-else dir="ltr">{{ props.subscription.workspace_url }}</bdi>
    </SharedPropertyRow>
    <SharedPropertyRow :label="t('subscriptions.usage.title')">
      <ul v-if="props.subscription.usage_reported_at" class="flex flex-col gap-1" data-testid="subscriptions-usage">
        <li v-for="line in props.subscription.lines" :key="line.id" class="flex flex-wrap justify-between gap-x-3">
          <span>{{ line.product_name }}</span>
          <span class="tabular-nums">{{ line.usage_limit ? t('subscriptions.usage.ofLimit', { used: line.usage_used, limit: line.usage_limit }) : line.usage_used }}</span>
        </li>
      </ul>
      <span v-else class="text-muted" data-testid="subscriptions-usage-empty">{{ t('subscriptions.usage.never') }}</span>
    </SharedPropertyRow>
    <SharedPropertyRow v-if="props.subscription.usage_reported_at" :label="t('subscriptions.usage.updatedAt')" data-testid="subscriptions-usage-updated"><bdi dir="ltr" class="tabular-nums">{{ formatDateTime(props.subscription.usage_reported_at) }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('subscriptions.refund.title')">
      <span class="flex flex-col gap-1" data-testid="subscriptions-refund">
        <SharedStatusBadge :tone="refundHeld ? 'warning' : props.subscription.refund.allowed ? 'success' : 'neutral'" :label="t(refundHeld ? 'subscriptions.refund.pendingVerification' : props.subscription.refund.allowed ? 'subscriptions.refund.allowed' : 'subscriptions.refund.notAllowed')" size="sm" />
        <span class="text-sm text-muted">{{ t(refundHeld && props.subscription.refund_due_at ? 'subscriptions.refund.reason.founding_execution_held_due' : `subscriptions.refund.reason.${props.subscription.refund.reason}`) }}</span>
      </span>
    </SharedPropertyRow>
  </SharedPropertiesPanel>
</template>
