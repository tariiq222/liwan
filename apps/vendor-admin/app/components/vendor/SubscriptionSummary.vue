<script setup lang="ts">
import { customerDisplayBadge } from '@/utils/vendorBadges'
import { orderFulfillmentBadge, orderPaymentBadge } from '@/utils/vendorSubscriptions'
import type { AgreementTerms, SubscriptionView } from '@liwan/commercial-contracts'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { cardExpiryLabel, maskedCardNumber, savedCardState } from '@liwan/commercial-ui/app/utils/paymentMethod'
import { sar } from '@/utils/vendorCommercial'
import { formatBusinessDate } from '@/utils/vendorTime'
import { subscriptionDisplayState, targetStatus } from '@/utils/vendorSubscriptions'
const props = defineProps<{ subscription: SubscriptionView; /** The terms of the agreement in force; none while there is none, or it may not be read. */ agreed?: AgreementTerms }>()
const { t, locale } = useI18n()
// The subscription's own state; a vendor suspension is shown beside it, never instead of it.
const ownDisplay = computed(() => subscriptionDisplayState({ ...props.subscription, vendor_suspended: false }))
const status = computed(() => targetStatus(props.subscription))
const date = (value: string | null | undefined) => (value ? formatBusinessDate(value) : null)
const card = computed(() => props.subscription.auto_renew.payment_method)
const cardState = computed(() => (card.value ? savedCardState(card.value, new Date()) : null))
const CARD_TONE = { active: 'success', inactive: 'warning', expired: 'destructive' } as const
const order = computed(() => props.subscription.pending_order)
const ended = computed(() => props.subscription.state === 'cancelled')
</script>
<template>
  <div class="space-y-4" data-slot="subscription-summary">
    <SharedPropertiesPanel>
      <SharedPropertyRow :label="t('vendor.common.status')">
        <span class="inline-flex flex-wrap items-center gap-2">
          <SharedStatusBadge :tone="customerDisplayBadge(ownDisplay).tone" :label="t(customerDisplayBadge(ownDisplay).labelKey)" data-slot="own-state" />
          <SharedStatusBadge v-if="subscription.vendor_suspended" tone="destructive" :label="t('vendor.customers.sub.vendorSuspended')" data-slot="vendor-suspension" />
        </span>
      </SharedPropertyRow>
      <SharedPropertyRow :label="t('vendor.customers.sub.ownState')">{{ t(`vendor.customers.sub.ownStates.${subscription.state}`) }}</SharedPropertyRow>
      <SharedPropertyRow v-if="agreed" :label="t('vendor.agreements.fields.recurring')" data-slot="agreed-amount"><bdi dir="ltr" class="tabular-nums">{{ formatCommercialMoney(sar(agreed.recurring_minor), locale) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('vendor.agreements.fields.cadence')" :value="subscription.applied ? cadenceLabel(subscription.applied.cadence, t) : null" />
      <!-- What ended has no period and no renewal: the day it stopped instead. -->
      <SharedPropertyRow v-if="ended" :label="t('vendor.customers.sub.endedOn')" :value="date(subscription.ended_on) ?? t('vendor.common.unknown')" data-slot="ended-on" />
      <template v-else>
        <SharedPropertyRow :label="t('vendor.customers.sub.period')" :value="subscription.current_period ? t('vendor.customers.sub.periodRange', { from: date(subscription.current_period.start), to: date(subscription.current_period.end) }) : null" />
        <SharedPropertyRow :label="t('vendor.customers.renewal')" :value="date(subscription.renewal_at)" />
      </template>
      <SharedPropertyRow :label="t('vendor.customers.sub.autoRenew')" :value="subscription.auto_renew.enabled ? t('vendor.common.yes') : t('vendor.common.no')" />
      <SharedPropertyRow :label="t('vendor.customers.sub.card')" data-slot="saved-card">
        <template v-if="card && cardState">
          <span class="inline-flex flex-wrap items-center gap-2"><span class="capitalize">{{ card.brand }}</span> <bdi dir="ltr" class="tabular-nums">{{ maskedCardNumber(card) }}</bdi><SharedStatusBadge :tone="CARD_TONE[cardState]" :label="t(`vendor.customers.sub.cardState.${cardState}`)" /></span>
        </template>
        <template v-else>{{ t('vendor.customers.sub.cardNone') }}</template>
      </SharedPropertyRow>
      <SharedPropertyRow v-if="card" :label="t('vendor.customers.sub.cardExpiry')"><bdi dir="ltr" class="tabular-nums">{{ cardExpiryLabel(card) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-if="subscription.trial_ends_at" :label="t('vendor.customers.sub.trialEnds')" :value="date(subscription.trial_ends_at)" />
      <SharedPropertyRow v-if="subscription.grace_ends_at" :label="t('vendor.customers.sub.graceEnds')" :value="date(subscription.grace_ends_at)" />
      <slot />
    </SharedPropertiesPanel>
    <slot name="card-actions" />
    <UAlert v-if="status !== 'applied_only' && status !== 'none'" :color="status === 'target_failed' ? 'error' : 'info'" variant="subtle" :ui="{ title: 'text-default', description: 'text-default' }" :title="t(`vendor.customers.target.${status}`)" :description="t(`vendor.customers.target.${status}Hint`)" />
    <section v-if="order" class="space-y-3 rounded-control p-4 ring ring-default" aria-labelledby="pending-order-title" data-slot="pending-order">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h3 id="pending-order-title" class="text-sm font-semibold text-highlighted">{{ t('vendor.customers.sub.pendingOrder') }} · {{ t(`vendor.customers.order.kind.${order.kind}`) }}</h3>
        <span class="inline-flex flex-wrap items-center gap-1.5" data-slot="order-state-badge">
          <SharedStatusBadge :tone="orderPaymentBadge(order).tone" :label="t(orderPaymentBadge(order).labelKey)" />
          <SharedStatusBadge variant="outline" :tone="orderFulfillmentBadge(order).tone" :label="t(orderFulfillmentBadge(order).labelKey)" />
        </span>
      </div>
      <dl class="grid gap-3 text-sm sm:grid-cols-2">
        <div><dt class="text-muted">{{ t('vendor.customers.order.due') }}</dt><dd class="font-semibold tabular-nums"><bdi dir="ltr">{{ formatCommercialMoney(order.due_now, locale) }}</bdi></dd></div>
        <div><dt class="text-muted">{{ t('vendor.customers.order.created') }}</dt><dd class="tabular-nums"><bdi dir="ltr">{{ date(order.created_at) }}</bdi></dd></div>
      </dl>
      <slot name="order-actions" />
    </section>
  </div>
</template>
