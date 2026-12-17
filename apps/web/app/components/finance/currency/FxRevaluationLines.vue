<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FxRevaluationLine } from '@liwan/contracts'
import Money from '../invoices/Money.vue'
import { FX_PAGE_SIZE, formatRate } from './currencyModel'

// The basis of a revaluation, one row per revalued item or account, ordered by currency then account: the foreign residual,
// the rate, the historical company amount, the target carrying adjustment, what earlier runs left outstanding and this
// run's adjustment.
const props = defineProps<{ lines: { items: FxRevaluationLine[]; total: number }; page: number; loading?: boolean; disabled?: boolean }>()
const emit = defineEmits<{ 'update:page': [page: number] }>()
const { t } = useI18n()
const pages = computed(() => Math.max(1, Math.ceil(props.lines.total / FX_PAGE_SIZE)))
const end = { class: { th: 'text-end', td: 'text-end' } }
const columns = computed<TableColumn<FxRevaluationLine>[]>(() => [
  { id: 'currency', header: t('financeCurrency.fx.lines.currency') },
  { id: 'account', header: t('financeCurrency.fx.lines.account'), meta: { title: true } as TableColumn<FxRevaluationLine>['meta'] },
  { id: 'partner', header: t('financeCurrency.fx.lines.partner') },
  { id: 'residual_currency', header: t('financeCurrency.fx.lines.residualCurrency'), meta: end },
  { id: 'rate', header: t('financeCurrency.fx.lines.rate'), meta: end },
  { id: 'residual_company', header: t('financeCurrency.fx.lines.residualCompany'), meta: end },
  { id: 'target', header: t('financeCurrency.fx.lines.target'), meta: end },
  { id: 'previous', header: t('financeCurrency.fx.lines.previous'), meta: end },
  { id: 'adjustment', header: t('financeCurrency.fx.lines.adjustment'), meta: end },
])
const dash = computed(() => t('app.notAvailable'))
const rowKey = (line: FxRevaluationLine) => `${line.currency}-${line.account.id}-${line.partner?.id ?? 0}-${line.item_id ?? 0}`
</script>

<template>
  <SharedListCard data-testid="finance-fx-lines">
    <SharedEmptyState v-if="!loading && lines.items.length === 0" icon="i-lucide-circle-check" class="m-(--liwan-card-pad-dense)" :title="t('financeCurrency.fx.lines.empty')" />
    <div v-else class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,960px)]">
      <SharedDataTable bare :rows="lines.items" :columns="columns" :row-key="rowKey" :loading="loading" :caption="t('financeCurrency.fx.lines.title')">
        <template #currency-cell="{ row }"><bdi dir="ltr" class="font-semibold">{{ row.original.currency }}</bdi></template>
        <template #account-cell="{ row }">
          <span class="flex min-w-0 flex-col">
            <span class="truncate">{{ row.original.account.name }}</span>
            <span v-if="row.original.date_maturity" class="text-xs text-muted">{{ t('financeCurrency.fx.lines.maturity') }} <bdi class="tabular-nums">{{ row.original.date_maturity }}</bdi></span>
          </span>
        </template>
        <template #partner-cell="{ row }">{{ row.original.partner?.name ?? dash }}</template>
        <template #residual_currency-cell="{ row }"><Money :amount="row.original.residual_currency" :currency="row.original.currency" /></template>
        <template #rate-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatRate(row.original.rate) }}</bdi></template>
        <template #residual_company-cell="{ row }"><Money :amount="row.original.residual_company" /></template>
        <template #target-cell="{ row }"><Money :amount="row.original.target" /></template>
        <template #previous-cell="{ row }"><Money :amount="row.original.previous" /></template>
        <template #adjustment-cell="{ row }"><span :class="row.original.adjustment < 0 ? 'text-error' : 'text-highlighted'" class="font-semibold"><Money :amount="row.original.adjustment" /></span></template>
        <template #mobile-row="{ row }">
          <div class="flex min-w-0 flex-col gap-1">
            <span class="flex items-center justify-between gap-2">
              <span class="min-w-0 truncate font-semibold text-highlighted"><bdi dir="ltr">{{ row.currency }}</bdi> · {{ row.account.name }}</span>
              <Money :amount="row.adjustment" />
            </span>
            <span class="text-sm text-muted">{{ row.partner?.name ?? dash }} · <Money :amount="row.residual_currency" :currency="row.currency" /> × <bdi dir="ltr" class="tabular-nums">{{ formatRate(row.rate) }}</bdi></span>
          </div>
        </template>
      </SharedDataTable>
    </div>
    <template v-if="lines.total > 0" #footer>
      <SharedListFooter :count-label="t('financeCurrency.fx.lines.footer', { shown: lines.items.length, total: lines.total }, lines.total)" :page="page" :pages="pages" :disabled="disabled || loading" count-test-id="finance-fx-lines-count" @update:page="value => emit('update:page', value)" />
    </template>
  </SharedListCard>
</template>
