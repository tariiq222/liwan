<script setup lang="ts">
import type { Subscription } from '@liwan/contracts'
import { SUBSCRIPTION_DELIVERY_TONE } from '@/composables/subscriptions/subscriptionsStatus'

// Where the customer's workspace stands (the delivery state the delivery side reported, its reason when it failed, the link to
// the workspace once it exists) and whether a payment would be refunded today, with the reason the server gives.
const props = defineProps<{ subscription: Pick<Subscription, 'delivery_state' | 'delivery_reason' | 'workspace_url' | 'refund'> }>()
const { t } = useI18n()
// A link is shown only when it is an https address: the delivery side reports one, and anything else is plain text.
const workspaceLink = computed(() => props.subscription.workspace_url?.startsWith('https://') ? props.subscription.workspace_url : null)
</script>

<template>
  <SharedPropertiesPanel :title="t('subscriptions.record.delivery')" data-testid="subscriptions-delivery">
    <SharedPropertyRow :label="t('subscriptions.delivery.state')">
      <SharedStatusBadge :tone="SUBSCRIPTION_DELIVERY_TONE[props.subscription.delivery_state]" :label="t(`subscriptions.delivery.${props.subscription.delivery_state}`)" size="sm" data-testid="subscriptions-delivery-state" />
    </SharedPropertyRow>
    <SharedPropertyRow v-if="props.subscription.delivery_reason" :label="t('subscriptions.delivery.reason')" :value="props.subscription.delivery_reason" data-testid="subscriptions-delivery-reason" />
    <SharedPropertyRow v-if="props.subscription.workspace_url" :label="t('subscriptions.delivery.workspace')">
      <a v-if="workspaceLink" :href="workspaceLink" target="_blank" rel="noopener noreferrer" class="text-primary hover:underline" dir="ltr">{{ workspaceLink }}</a>
      <bdi v-else dir="ltr">{{ props.subscription.workspace_url }}</bdi>
    </SharedPropertyRow>
    <SharedPropertyRow :label="t('subscriptions.refund.title')">
      <span class="flex flex-col gap-1" data-testid="subscriptions-refund">
        <SharedStatusBadge :tone="props.subscription.refund.allowed ? 'success' : 'neutral'" :label="t(props.subscription.refund.allowed ? 'subscriptions.refund.allowed' : 'subscriptions.refund.notAllowed')" size="sm" />
        <span class="text-sm text-muted">{{ t(`subscriptions.refund.reason.${props.subscription.refund.reason}`) }}</span>
      </span>
    </SharedPropertyRow>
  </SharedPropertiesPanel>
</template>
