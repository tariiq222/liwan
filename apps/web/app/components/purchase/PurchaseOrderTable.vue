<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { RouteLocationRaw } from 'vue-router'
import type { PurchaseOrderListItem } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { formatCurrency } from '@/utils/formatCurrency'
import { PURCHASE_BILLING_TONE, PURCHASE_RECEIPT_TONE, PURCHASE_STATE_TONE } from './purchaseStatus'

// The rows of the purchase list. The page owns the query, filters and paging; this renders the loaded page.
const props = defineProps<{ rows: PurchaseOrderListItem[]; loading: boolean; error: unknown; recordTo: (order: PurchaseOrderListItem) => RouteLocationRaw }>()
const emit = defineEmits<{ retry: [] }>()
const { t, locale } = useI18n()

const NUMBER_LINK = 'block min-w-0 truncate text-base font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary'
function column(id: string, header: string, width: string, fit = true, title = false, end = false): TableColumn<PurchaseOrderListItem> {
  const cell = fit ? 'whitespace-nowrap' : 'max-w-0 overflow-hidden text-ellipsis whitespace-nowrap'
  const align = end ? 'text-end' : 'text-start'
  return { id, header, meta: { ...(title ? { title: true } : {}), class: { th: `${align} ${width}`, td: `${align} ${cell} ${width}` } } as TableColumn<PurchaseOrderListItem>['meta'] }
}
const columns = computed<TableColumn<PurchaseOrderListItem>[]>(() => [
  column('number', t('purchase.columns.number'), 'w-[136px] min-w-[136px]', true, true),
  column('vendor', t('purchase.columns.vendor'), 'min-w-[200px]', false),
  column('date', t('purchase.columns.date'), 'w-[120px] min-w-[120px]'),
  column('state', t('purchase.columns.state'), 'w-[160px] min-w-[160px]'),
  column('receipt', t('purchase.columns.receipt'), 'w-[140px] min-w-[140px]'),
  column('billing', t('purchase.columns.billing'), 'w-[140px] min-w-[140px]'),
  column('total', t('purchase.columns.total'), 'w-[152px] min-w-[152px]', true, false, true),
])
const money = (order: PurchaseOrderListItem) => formatCurrency(order.amount_total, order.currency.name, locale.value)
</script>

<template>
  <div class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,960px)] [&_table]:table-fixed">
    <SharedDataTable bare :rows="props.rows" :columns="columns" row-key="id" :row-to="props.recordTo" :loading="props.loading" :error="props.error" :caption="t('purchase.title')" @retry="emit('retry')">
      <template #number-cell="{ row }">
        <NuxtLink :to="props.recordTo(row.original)" :class="NUMBER_LINK" data-testid="purchase-order-link"><bdi dir="ltr">{{ row.original.number }}</bdi></NuxtLink>
      </template>
      <template #vendor-cell="{ row }">{{ row.original.vendor.name }}</template>
      <template #date-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatDate(row.original.order_date) }}</bdi></template>
      <template #state-cell="{ row }"><SharedStatusBadge :tone="PURCHASE_STATE_TONE[row.original.state]" :label="t(`purchase.state.${row.original.state}`)" size="sm" /></template>
      <template #receipt-cell="{ row }"><SharedStatusBadge :tone="PURCHASE_RECEIPT_TONE[row.original.receipt_status]" :label="t(`purchase.receiptStatus.${row.original.receipt_status}`)" size="sm" /></template>
      <template #billing-cell="{ row }"><SharedStatusBadge :tone="PURCHASE_BILLING_TONE[row.original.billing_status]" :label="t(`purchase.billingStatus.${row.original.billing_status}`)" size="sm" /></template>
      <template #total-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ money(row.original) }}</bdi></template>
      <template #mobile-row="{ row }">
        <NuxtLink :to="props.recordTo(row)" class="flex min-w-0 flex-col gap-1">
          <span class="flex min-w-0 items-center justify-between gap-2">
            <span class="min-w-0 truncate font-semibold text-highlighted"><bdi dir="ltr">{{ row.number }}</bdi></span>
            <SharedStatusBadge :tone="PURCHASE_STATE_TONE[row.state]" :label="t(`purchase.state.${row.state}`)" size="sm" />
          </span>
          <span class="truncate text-sm text-muted">{{ row.vendor.name }} · <bdi dir="ltr">{{ money(row) }}</bdi></span>
          <span class="flex flex-wrap items-center gap-1">
            <SharedStatusBadge :tone="PURCHASE_RECEIPT_TONE[row.receipt_status]" :label="t(`purchase.receiptStatus.${row.receipt_status}`)" size="sm" />
            <SharedStatusBadge :tone="PURCHASE_BILLING_TONE[row.billing_status]" :label="t(`purchase.billingStatus.${row.billing_status}`)" size="sm" />
          </span>
        </NuxtLink>
      </template>
    </SharedDataTable>
  </div>
</template>
