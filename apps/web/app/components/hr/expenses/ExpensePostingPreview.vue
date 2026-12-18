<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { HrExpensePostingPreview } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { formatExpenseAmount } from '@/utils/hrExpenses'

// The accounting entry a posting would create, shown inline before the claim is posted: the entry's date and journal,
// what the server found that blocks it (the same codes as its refusals), the lines and their totals.
type Line = HrExpensePostingPreview['lines'][number]
const props = defineProps<{ preview: HrExpensePostingPreview; currency: string }>()

const { t, te, locale } = useI18n()

const amount = (value: number) => formatExpenseAmount(value, props.currency, locale.value)
const columns = computed<TableColumn<Line>[]>(() => [
  { id: 'account', header: t('hrExpenses.preview.columns.account'), meta: { class: { th: 'min-w-52 w-[34%]', td: 'max-w-0' } } },
  { id: 'analytic', header: t('hrExpenses.preview.columns.analytic'), meta: { class: { th: 'w-44', td: 'w-44 max-w-0' } } },
  { id: 'employee', header: t('hrExpenses.preview.columns.employee'), meta: { class: { th: 'w-44', td: 'w-44 max-w-0' } } },
  { id: 'debit', header: t('hrExpenses.preview.columns.debit'), meta: { class: { th: 'w-32', td: 'w-32 whitespace-nowrap' } } },
  { id: 'credit', header: t('hrExpenses.preview.columns.credit'), meta: { class: { th: 'w-32', td: 'w-32 whitespace-nowrap' } } },
])
const warnings = computed(() => props.preview.warnings.map(warning => ({
  code: warning.code,
  text: te(`hrExpenses.errors.${warning.code}`) ? t(`hrExpenses.errors.${warning.code}`) : warning.code,
})))
const lineKey = (line: Line) => `${line.account.id}:${line.analytic_account?.id ?? 0}:${line.employee?.id ?? 0}:${line.debit}:${line.credit}`
</script>

<template>
  <div class="grid gap-3" data-testid="hr-expense-posting-preview">
    <h3 class="font-semibold text-highlighted">{{ t('hrExpenses.preview.title') }}</h3>
    <dl class="flex flex-wrap gap-x-6 gap-y-1 text-sm">
      <div class="flex gap-1"><dt class="text-muted">{{ t('hrExpenses.preview.date') }}:</dt><dd class="tabular-nums">{{ formatDate(props.preview.date) }}</dd></div>
      <div class="flex gap-1"><dt class="text-muted">{{ t('hrExpenses.preview.journal') }}:</dt><dd>{{ props.preview.journal.name }}</dd></div>
    </dl>
    <UAlert
      v-if="warnings.length"
      role="alert"
      color="warning"
      variant="subtle"
      icon="i-lucide-triangle-alert"
      :title="t('hrExpenses.preview.warningsTitle')"
      data-testid="hr-expense-posting-warnings"
    >
      <template #description>
        <ul class="list-disc ps-5">
          <li v-for="warning in warnings" :key="warning.code">{{ warning.text }}</li>
        </ul>
      </template>
    </UAlert>
    <SharedDataTable
      :rows="props.preview.lines"
      :columns="columns"
      :row-key="lineKey"
      :empty-text="t('hrExpenses.preview.empty')"
      :caption="t('hrExpenses.preview.title')"
    >
      <template #account-cell="{ row }"><span class="block min-w-0 truncate"><span class="tabular-nums text-muted">{{ row.original.account.code }}</span> {{ row.original.account.name }}</span></template>
      <template #analytic-cell="{ row }"><span class="block min-w-0 truncate">{{ row.original.analytic_account?.name ?? '—' }}</span></template>
      <template #employee-cell="{ row }"><span class="block min-w-0 truncate">{{ row.original.employee?.name ?? '—' }}</span></template>
      <template #debit-cell="{ row }"><span class="tabular-nums">{{ row.original.debit ? amount(row.original.debit) : '—' }}</span></template>
      <template #credit-cell="{ row }"><span class="tabular-nums">{{ row.original.credit ? amount(row.original.credit) : '—' }}</span></template>
      <template #mobile-row="{ row }">
        <div class="flex items-center justify-between gap-2">
          <span class="font-semibold text-highlighted">{{ row.account.name }}</span>
          <span class="tabular-nums">{{ amount(row.debit || row.credit) }}</span>
        </div>
        <p class="mt-1 text-sm text-muted">{{ row.employee?.name ?? row.analytic_account?.name ?? '' }}</p>
      </template>
    </SharedDataTable>
    <p class="flex flex-wrap justify-end gap-x-6 text-sm font-semibold" data-testid="hr-expense-posting-totals">
      <span>{{ t('hrExpenses.preview.totals') }}</span>
      <span class="tabular-nums">{{ t('hrExpenses.preview.columns.debit') }}: {{ amount(props.preview.debit) }}</span>
      <span class="tabular-nums">{{ t('hrExpenses.preview.columns.credit') }}: {{ amount(props.preview.credit) }}</span>
    </p>
  </div>
</template>
