<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { RouteLocationRaw } from 'vue-router'
import type { HrCustody } from '@liwan/contracts'
import { formatExpenseAmount, hrCustodyBadge } from '@/utils/hrExpenses'

// The custody table of /hr/custody: one row per custody with its employee, purpose, amount, what is still held and the
// state pill. It is a bare SharedDataTable inside the page's SharedListCard.
const props = defineProps<{
  custodies: HrCustody[]
  rowTo: (row: HrCustody) => RouteLocationRaw
  caption: string
  loading?: boolean
}>()

const { t, locale } = useI18n()

const columns = computed<TableColumn<HrCustody>[]>(() => [
  { accessorKey: 'employee', header: t('hrExpenses.custody.columns.custody'), meta: { title: true } },
  { accessorKey: 'purpose', header: t('hrExpenses.custody.columns.purpose') },
  { accessorKey: 'amount', header: t('hrExpenses.custody.columns.amount') },
  { accessorKey: 'balance', header: t('hrExpenses.custody.columns.balance') },
  { accessorKey: 'state', header: t('hrExpenses.custody.columns.state'), meta: { class: { th: 'w-[130px]', td: 'w-[130px]' } } },
])

function badge(custody: HrCustody) {
  const entry = hrCustodyBadge(custody.state)
  return { tone: entry.tone, label: t(entry.labelKey) }
}
const money = (custody: HrCustody, value: number) => formatExpenseAmount(value, custody.currency, locale.value)
</script>

<template>
  <SharedDataTable
    bare
    :rows="props.custodies"
    :columns="columns"
    row-key="id"
    :row-to="props.rowTo"
    :loading="props.loading"
    :caption="props.caption"
  >
    <template #employee-cell="{ row }">
      <span class="font-semibold text-highlighted">{{ row.original.employee.name }}</span>
      <div class="mt-0.5"><SharedRecordNumber :value="row.original.name" :data-testid="`hr-custody-row-${row.original.id}`" /></div>
    </template>
    <template #purpose-cell="{ row }"><span class="line-clamp-2">{{ row.original.purpose }}</span></template>
    <template #amount-cell="{ row }"><span class="tabular-nums">{{ money(row.original, row.original.amount) }}</span></template>
    <template #balance-cell="{ row }"><span class="font-semibold tabular-nums text-highlighted">{{ money(row.original, row.original.balance) }}</span></template>
    <template #state-cell="{ row }">
      <SharedStatusBadge size="sm" :tone="badge(row.original).tone" :label="badge(row.original).label" data-testid="hr-custody-state" />
    </template>
    <template #mobile-row="{ row }">
      <div class="flex items-center justify-between gap-2">
        <SharedRecordNumber :value="row.name" />
        <SharedStatusBadge size="sm" :tone="badge(row).tone" :label="badge(row).label" />
      </div>
      <p class="mt-1 font-semibold text-highlighted">{{ row.employee.name }}</p>
      <p class="mt-1 text-sm">{{ row.purpose }} · {{ money(row, row.balance) }}</p>
    </template>
  </SharedDataTable>
</template>
