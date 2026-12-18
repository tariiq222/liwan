<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { RouteLocationRaw } from 'vue-router'
import type { HrExpenseClaimSummary } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { formatExpenseAmount, hrExpenseClaimBadge } from '@/utils/hrExpenses'

// The claims table of /hr/expenses: one row per claim with its claimant, date, funding, total and the state pill.
// It is a bare SharedDataTable inside the page's SharedListCard.
const props = defineProps<{
  claims: HrExpenseClaimSummary[]
  rowTo: (row: HrExpenseClaimSummary) => RouteLocationRaw
  caption: string
  loading?: boolean
}>()

const { t, locale } = useI18n()

const columns = computed<TableColumn<HrExpenseClaimSummary>[]>(() => [
  { accessorKey: 'employee', header: t('hrExpenses.columns.claim'), meta: { title: true } },
  { accessorKey: 'date', header: t('hrExpenses.columns.date') },
  { accessorKey: 'funding', header: t('hrExpenses.columns.funding') },
  { accessorKey: 'total', header: t('hrExpenses.columns.total') },
  { accessorKey: 'state', header: t('hrExpenses.columns.state'), meta: { class: { th: 'w-[150px]', td: 'w-[150px]' } } },
])

function badge(claim: HrExpenseClaimSummary) {
  const entry = hrExpenseClaimBadge(claim.state)
  return { tone: entry.tone, label: t(entry.labelKey) }
}
const amount = (claim: HrExpenseClaimSummary) => formatExpenseAmount(claim.total, claim.currency, locale.value)
</script>

<template>
  <SharedDataTable
    bare
    :rows="props.claims"
    :columns="columns"
    row-key="id"
    :row-to="props.rowTo"
    :loading="props.loading"
    :caption="props.caption"
  >
    <template #employee-cell="{ row }">
      <span class="font-semibold text-highlighted">{{ row.original.employee.name }}</span>
      <div class="mt-0.5"><SharedRecordNumber :value="row.original.name" :data-testid="`hr-expense-row-${row.original.id}`" /></div>
    </template>
    <template #date-cell="{ row }"><span class="tabular-nums">{{ formatDate(row.original.date) }}</span></template>
    <template #funding-cell="{ row }">
      {{ t(`hrExpenses.funding.${row.original.funding}`) }}
      <span v-if="row.original.custody" class="block text-xs text-muted">{{ row.original.custody.name }}</span>
    </template>
    <template #total-cell="{ row }"><span class="font-semibold tabular-nums text-highlighted">{{ amount(row.original) }}</span></template>
    <template #state-cell="{ row }">
      <SharedStatusBadge size="sm" :tone="badge(row.original).tone" :label="badge(row.original).label" data-testid="hr-expense-state" />
    </template>
    <template #mobile-row="{ row }">
      <div class="flex items-center justify-between gap-2">
        <SharedRecordNumber :value="row.name" />
        <SharedStatusBadge size="sm" :tone="badge(row).tone" :label="badge(row).label" />
      </div>
      <p class="mt-1 font-semibold text-highlighted">{{ row.employee.name }}</p>
      <p class="mt-1 text-sm">{{ formatDate(row.date) }} · {{ amount(row) }}</p>
    </template>
  </SharedDataTable>
</template>
