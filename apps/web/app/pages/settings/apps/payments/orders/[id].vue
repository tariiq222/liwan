<script setup lang="ts">
import { statusTag } from '@liwan/ui/app/utils/pageHeaderTag'
import PaymentOrderDetail from '@/components/payments/PaymentOrderDetail.vue'
import { adminListQuery, adminPathWithQuery } from '@/composables/adminSettingsPaths'
import { paymentOrderBadge } from '@/composables/paymentOrders'
import { ApiError } from '@/composables/useApi'
import { usePaymentOrder } from '@/composables/usePaymentOrders'
import { queryPositiveInt } from '@/utils/routeQuery'

// One online order. The address carries the filters of the list it was opened from, so the way back (the trail and
// Escape) returns to that list as it was.
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const id = computed(() => queryPositiveInt(route.params.id))
const returnTo = computed(() => adminPathWithQuery('/settings/apps/payments/orders', adminListQuery(route.query, ['refund_due', 'needs_attention', 'state', 'page'])))
const forbidden = computed(() => !can('payments.orders.read'))
const query = usePaymentOrder(id)
const order = computed(() => query.data.value)
const pageError = computed(() => query.error.value ?? (id.value || forbidden.value ? null : new ApiError(404, 'not_found', t('payments.onlineOrders.refund.errors.notFound'))))
const title = computed(() => order.value ? t('payments.onlineOrders.detail.title', { number: order.value.number }) : t('payments.onlineOrders.title'))
const tags = computed(() => {
  if (!order.value) return []
  const { tone, labelKey } = paymentOrderBadge(order.value.status)
  return [
    statusTag({ tone, label: t(labelKey) }, 'payment-order-status'),
    ...(order.value.needs_attention ? [statusTag({ tone: 'warning', label: t('payments.onlineOrders.needsAttention') }, 'payment-order-attention')] : []),
  ]
})
</script>

<template>
  <SharedRecordPage
    data-testid="payment-order-page"
    :title="title"
    :tags="tags"
    :back-to="returnTo"
    :back-label="t('payments.onlineOrders.title')"
    :loading="query.isLoading.value"
    :error="pageError"
    :keep-content="!!order"
    @retry="query.refetch()"
  >
    <SharedForbiddenState v-if="forbidden" :description="t('errors.forbidden')" />
    <PaymentOrderDetail v-else-if="order" :key="order.id" :order="order" />
  </SharedRecordPage>
</template>
