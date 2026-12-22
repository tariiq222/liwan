<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { RouteLocationRaw } from 'vue-router'
import type { SubscriptionSummary } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { formatCurrency } from '@/utils/formatCurrency'
import SubscriptionsStatusTags from './SubscriptionsStatusTags.vue'

// The rows of the subscriptions list. The page owns the query, filters and paging; this renders the loaded page.
const props = defineProps<{ rows: SubscriptionSummary[]; loading: boolean; error: unknown; recordTo: (subscription: SubscriptionSummary) => RouteLocationRaw }>()
const emit = defineEmits<{ retry: [] }>()
const { t, locale } = useI18n()

const NUMBER_LINK = 'block min-w-0 truncate text-base font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary'
function column(id: string, header: string, width: string, fit = true, title = false, end = false): TableColumn<SubscriptionSummary> {
  const cell = fit ? 'whitespace-nowrap' : 'max-w-0 overflow-hidden text-ellipsis whitespace-nowrap'
  const align = end ? 'text-end' : 'text-start'
  return { id, header, meta: { ...(title ? { title: true } : {}), class: { th: `${align} ${width}`, td: `${align} ${cell} ${width}` } } as TableColumn<SubscriptionSummary>['meta'] }
}
const columns = computed<TableColumn<SubscriptionSummary>[]>(() => [
  column('reference', t('subscriptions.columns.reference'), 'w-[136px] min-w-[136px]', true, true),
  column('customer', t('subscriptions.columns.customer'), 'min-w-[200px]', false),
  column('status', t('subscriptions.columns.status'), 'w-[220px] min-w-[220px]'),
  column('cycle', t('subscriptions.columns.cycle'), 'w-[104px] min-w-[104px]'),
  column('founding', t('subscriptions.dates.foundingEnds'), 'w-[128px] min-w-[128px]'),
  column('renewal', t('subscriptions.dates.renewal'), 'w-[128px] min-w-[128px]'),
  column('covered', t('subscriptions.dates.coveredUntil'), 'w-[128px] min-w-[128px]'),
  column('amount', t('subscriptions.columns.amount'), 'w-[152px] min-w-[152px]', true, false, true),
])
const money = (subscription: SubscriptionSummary) => formatCurrency(subscription.amount, subscription.currency, locale.value)
const day = (value: string | null) => value ? formatDate(value) : '—'
</script>

<template>
  <div class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,1240px)] [&_table]:table-fixed">
    <SharedDataTable bare :rows="props.rows" :columns="columns" row-key="id" :row-to="props.recordTo" :loading="props.loading" :error="props.error" :caption="t('subscriptions.title')" @retry="emit('retry')">
      <template #reference-cell="{ row }">
        <NuxtLink :to="props.recordTo(row.original)" :class="NUMBER_LINK" data-testid="subscriptions-link"><bdi dir="ltr">{{ row.original.reference }}</bdi></NuxtLink>
      </template>
      <template #customer-cell="{ row }">{{ row.original.customer.name }}</template>
      <template #status-cell="{ row }"><SubscriptionsStatusTags :subscription="row.original" /></template>
      <template #cycle-cell="{ row }">{{ t(`subscriptions.cycle.${row.original.cycle}`) }}</template>
      <template #founding-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ day(row.original.founding_ends_on) }}</bdi></template>
      <template #renewal-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ day(row.original.renewal_date) }}</bdi></template>
      <template #covered-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ day(row.original.covered_until) }}</bdi></template>
      <template #amount-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ money(row.original) }}</bdi></template>
      <template #mobile-row="{ row }">
        <NuxtLink :to="props.recordTo(row)" class="flex min-w-0 flex-col gap-1">
          <span class="flex min-w-0 items-center justify-between gap-2">
            <span class="min-w-0 truncate font-semibold text-highlighted"><bdi dir="ltr">{{ row.reference }}</bdi></span>
            <SubscriptionsStatusTags :subscription="row" />
          </span>
          <span class="truncate text-sm text-muted">{{ row.customer.name }} · <bdi dir="ltr">{{ money(row) }}</bdi> · {{ t(`subscriptions.cycle.${row.cycle}`) }}</span>
          <span class="truncate text-sm text-muted">{{ t('subscriptions.dates.renewal') }}: <bdi dir="ltr">{{ day(row.renewal_date) }}</bdi></span>
        </NuxtLink>
      </template>
    </SharedDataTable>
  </div>
</template>
