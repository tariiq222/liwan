<script setup lang="ts">
import type { SalesOrderDelivery } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { salesDeliveryErrorKey, salesRefusalKey } from '@/composables/sales/salesErrors'
import { useDeliverSalesOrder } from '@/composables/sales/useSalesDelivery'
import { DELIVERY_STATUS_TONE } from './salesStatus'

// The goods of an order on its record page (the bridge to Inventory): where the deliveries stand, what was ordered and what was
// delivered per goods line, and the delivery orders, each linking to its page in Inventory when the caller reads pickings. The
// delivery is made on request: the button asks inline first, and the server creates a delivery order only for goods that have
// none, so asking again is refused instead of repeated. The page shows the panel exactly when `order.delivery` is there.
const props = defineProps<{ delivery: SalesOrderDelivery; orderId: number }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: deliver, isPending } = useDeliverSalesOrder()
const asking = ref(false)
const created = ref(false)
const failure = ref<unknown>(null)
const number = (value: number) => new Intl.NumberFormat(locale.value === 'ar' ? 'ar-SA-u-nu-latn' : locale.value, { numberingSystem: 'latn' }).format(value)
const message = computed(() => {
  const key = salesDeliveryErrorKey(failure.value) ?? salesRefusalKey(failure.value)
  return key ? t(key) : saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain'))
})
// Another order starts without the previous one's question, refusal or confirmation.
watch(() => props.orderId, () => { asking.value = false; created.value = false; failure.value = null })
// The server can take the offer away under an open question (a refetch of the order): the question closes with it.
watch(() => props.delivery.can_deliver, (offered) => { if (!offered) asking.value = false })

async function create() {
  if (!hydrated.value || isPending.value) return
  failure.value = null
  created.value = false
  try {
    await deliver(props.orderId)
    asking.value = false
    created.value = true
  } catch (error) {
    failure.value = error
    asking.value = false
  }
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('sales.delivery.title')" data-testid="sales-delivery">
    <template v-if="delivery.can_deliver" #actions>
      <UButton type="button" color="neutral" variant="outline" size="sm" icon="i-lucide-truck" :label="t('sales.delivery.open')" :disabled="!hydrated || isPending" data-testid="sales-delivery-open" @click="asking = !asking" />
    </template>
    <div class="grid gap-4">
      <p class="text-sm text-muted">{{ t('sales.delivery.hint') }}</p>
      <div class="flex flex-wrap items-center gap-3">
        <SharedStatusBadge :tone="DELIVERY_STATUS_TONE[delivery.status]" :label="t(`sales.delivery.status.${delivery.status}`)" size="sm" data-testid="sales-delivery-status" />
      </div>
      <SharedInlineConfirm
        v-if="asking && delivery.can_deliver"
        color="primary"
        :title="t('sales.delivery.confirmTitle')"
        :description="t('sales.delivery.confirmHint')"
        :confirm-label="t('sales.delivery.confirmAction')"
        :cancel-label="t('app.cancel')"
        :pending="isPending"
        @confirm="create"
        @cancel="asking = false"
      />
      <UAlert v-if="created" role="status" color="success" variant="subtle" icon="i-lucide-truck" :title="t('sales.delivery.created')" data-testid="sales-delivery-created" />
      <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="message" data-testid="sales-delivery-error" />
      <ul class="divide-y divide-default" data-testid="sales-delivery-lines">
        <li v-for="line in delivery.lines" :key="line.line_id" class="flex flex-wrap items-start justify-between gap-x-4 gap-y-1 py-2 first:pt-0 last:pb-0" :data-testid="`sales-delivery-line-${line.line_id}`">
          <p class="min-w-0 flex-1 text-sm font-medium text-highlighted"><bdi>{{ line.product.name }}</bdi></p>
          <p class="text-sm text-muted">
            {{ t('sales.delivery.lines.delivered') }}: <bdi dir="ltr" class="tabular-nums text-highlighted" data-testid="sales-delivery-delivered">{{ number(line.delivered) }}</bdi>
            / {{ t('sales.delivery.lines.ordered') }}: <bdi dir="ltr" class="tabular-nums" data-testid="sales-delivery-ordered">{{ number(line.ordered) }}</bdi>
          </p>
        </li>
      </ul>
      <div class="grid gap-2">
        <p class="text-sm font-medium text-highlighted">{{ t('sales.delivery.pickings') }}</p>
        <p v-if="delivery.pickings === null" class="text-sm text-muted" data-testid="sales-delivery-pickings-hidden">{{ t('sales.delivery.pickingsHidden') }}</p>
        <p v-else-if="!delivery.pickings.length" class="text-sm text-muted" data-testid="sales-delivery-pickings-empty">{{ t('sales.delivery.noPickings') }}</p>
        <ul v-else class="grid gap-1" data-testid="sales-delivery-pickings">
          <li v-for="picking in delivery.pickings" :key="picking.id" class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1" :data-testid="`sales-delivery-picking-${picking.id}`">
            <NuxtLink :to="`/inventory/pickings/${picking.id}`" class="min-w-0 truncate font-semibold text-primary hover:underline" data-testid="sales-delivery-picking-link"><bdi dir="ltr">{{ picking.name }}</bdi></NuxtLink>
            <SharedStatusBadge tone="neutral" :label="t(`sales.delivery.pickingStates.${picking.state}`)" size="sm" />
          </li>
        </ul>
      </div>
    </div>
  </SharedRecordSection>
</template>
