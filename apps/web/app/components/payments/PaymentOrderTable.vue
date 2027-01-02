<script setup lang="ts">
import type { PaymentOrderItem } from '@liwan/contracts'
import type { TableColumn } from '@nuxt/ui'
import type { RouteLocationRaw } from 'vue-router'
import { formatLiwanDate } from '@liwan/ui/app/composables/calendarDate'
import { paymentOrderBadge } from '@/composables/paymentOrders'
import { formatCurrency } from '@/utils/formatCurrency'

// The online orders on SharedDataTable, each amount in its order's own currency; a row opens the order through `toFor`.
// Filters and pagination belong to the page.
const props = defineProps<{
  orders: PaymentOrderItem[]
  toFor: (id: number) => RouteLocationRaw
  loading?: boolean
  error?: unknown
  emptyText: string
  emptyIcon: string
}>()
defineEmits<{ retry: [] }>()
const { t, locale } = useI18n()

const orderTo = (order: PaymentOrderItem) => props.toFor(order.id)
const money = (amount: number, order: PaymentOrderItem) => formatCurrency(amount, order.currency, locale.value)
const badge = (order: PaymentOrderItem) => {
  const { tone, labelKey } = paymentOrderBadge(order.status)
  return { tone, label: t(labelKey) }
}
// `title` and `numeric` are SharedDataTable's own flags; TanStack's ColumnMeta does not declare them.
type ColumnMeta = TableColumn<PaymentOrderItem>['meta']
const columns = computed<TableColumn<PaymentOrderItem>[]>(() => [
  { id: 'number', header: t('payments.onlineOrders.columns.number') },
  { id: 'customer', header: t('payments.onlineOrders.columns.customer'), meta: { title: true } as ColumnMeta },
  { id: 'date', header: t('payments.onlineOrders.columns.date') },
  { id: 'status', header: t('payments.onlineOrders.columns.status') },
  { id: 'total', header: t('payments.onlineOrders.columns.total'), meta: { numeric: true } as ColumnMeta },
  { id: 'received', header: t('payments.onlineOrders.columns.received'), meta: { numeric: true } as ColumnMeta },
  { id: 'toRefund', header: t('payments.onlineOrders.columns.toRefund'), meta: { numeric: true } as ColumnMeta },
])
</script>

<template>
  <SharedDataTable
    bare
    fill-title
    :rows="props.orders"
    :columns="columns"
    row-key="id"
    :row-to="orderTo"
    :loading="props.loading"
    :error="props.error"
    :empty-text="props.emptyText"
    :empty-icon="props.emptyIcon"
    :caption="t('payments.onlineOrders.title')"
    data-testid="payment-orders-table"
    @retry="$emit('retry')"
  >
    <template #number-cell="{ row }">
      <NuxtLink :to="orderTo(row.original)" class="whitespace-nowrap font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :data-testid="`payment-orders-row-${row.original.id}`">
        <bdi dir="ltr">{{ row.original.number }}</bdi>
      </NuxtLink>
    </template>
    <template #customer-cell="{ row }"><span :title="row.original.customer">{{ row.original.customer }}</span></template>
    <template #date-cell="{ row }">
      <time dir="ltr" class="tabular-nums" :datetime="row.original.date">{{ formatLiwanDate(row.original.date) }}</time>
    </template>
    <template #status-cell="{ row }">
      <div class="flex flex-col items-start gap-1">
        <SharedStatusBadge size="sm" v-bind="badge(row.original)" />
        <SharedStatusBadge v-if="row.original.needs_attention" size="sm" tone="warning" variant="outline" icon="i-lucide-triangle-alert" :label="t('payments.onlineOrders.needsAttention')" :data-testid="`payment-orders-attention-${row.original.id}`" />
      </div>
    </template>
    <template #total-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ money(row.original.amount_total, row.original) }}</bdi></template>
    <template #received-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ money(row.original.amount_received, row.original) }}</bdi></template>
    <template #toRefund-cell="{ row }">
      <bdi dir="ltr" class="tabular-nums" :class="row.original.amount_to_refund > 0 ? 'font-semibold text-highlighted' : 'text-muted'">{{ money(row.original.amount_to_refund, row.original) }}</bdi>
    </template>
    <template #mobile-row="{ row }">
      <NuxtLink :to="orderTo(row)" class="grid min-w-0 gap-2 focus-visible:outline-none">
        <div class="flex min-w-0 items-start justify-between gap-2">
          <div class="min-w-0">
            <bdi dir="ltr" class="font-semibold text-highlighted">{{ row.number }}</bdi>
            <p class="break-words text-sm text-muted">{{ row.customer }}</p>
          </div>
          <div class="flex shrink-0 flex-col items-end gap-1">
            <SharedStatusBadge size="sm" v-bind="badge(row)" />
            <SharedStatusBadge v-if="row.needs_attention" size="sm" tone="warning" variant="outline" icon="i-lucide-triangle-alert" :label="t('payments.onlineOrders.needsAttention')" />
          </div>
        </div>
        <dl class="grid grid-cols-2 gap-2 text-xs text-muted">
          <div><dt>{{ t('payments.onlineOrders.columns.date') }}</dt><dd><time dir="ltr" class="tabular-nums" :datetime="row.date">{{ formatLiwanDate(row.date) }}</time></dd></div>
          <div><dt>{{ t('payments.onlineOrders.columns.total') }}</dt><dd><bdi dir="ltr" class="tabular-nums">{{ money(row.amount_total, row) }}</bdi></dd></div>
          <div><dt>{{ t('payments.onlineOrders.columns.received') }}</dt><dd><bdi dir="ltr" class="tabular-nums">{{ money(row.amount_received, row) }}</bdi></dd></div>
          <div><dt>{{ t('payments.onlineOrders.columns.toRefund') }}</dt><dd><bdi dir="ltr" class="tabular-nums">{{ money(row.amount_to_refund, row) }}</bdi></dd></div>
        </dl>
      </NuxtLink>
    </template>
  </SharedDataTable>
</template>
