<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceCurrencyRate } from '@liwan/contracts'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { h } from 'vue'
import { useDeleteCurrencyRate, useFinanceCurrencyRates, usePatchFinanceCurrency } from '@/composables/finance/useFinanceCurrency'
import { useRouteListFilters } from '@/composables/useRouteListFilters'
import { listReturnTo } from '../invoices/listLocation'
import { currencyErrorMessage, currencyPath, formatRate, RATE_PAGE_SIZE, rateEditable, rateFiltersFromQuery, rateListParams } from './currencyModel'
import type { CurrencyRecordState } from './useCurrencyRecord'

// A currency's record: its latest rate, the deactivation confirmation and the rates newest first, with a day range in the URL.
// A rate of the company can be edited or deleted; a global rate (no company) is read-only. `background`: the record behind a
// rate's create panel, which reads its filters from the panel's returnTo.
const props = defineProps<{ record: CurrencyRecordState; background?: boolean }>()
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const ownPath = computed(() => currencyPath(props.record.code ?? ''))
const { hydrated, filterQuery, update } = useRouteListFilters({
  background: () => props.background,
  fallbackPath: () => ownPath.value,
  safeReturnTo: (value, fallback) => listReturnTo(ownPath.value)(value, fallback),
})
const filters = computed(() => rateFiltersFromQuery(filterQuery.value))
const activeCount = computed(() => Number(!!filters.value.dateFrom) + Number(!!filters.value.dateTo))
const canManage = computed(() => can('finance.currency.manage') && !props.record.currency?.is_company_currency)
const rates = useFinanceCurrencyRates(() => props.record.code, () => rateListParams(filters.value), () => !!props.record.currency)
const items = computed(() => rates.data.value?.items ?? [])
const total = computed(() => rates.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / RATE_PAGE_SIZE)))
const showEmpty = computed(() => !rates.isPending.value && !rates.error.value && items.value.length === 0)

const patch = usePatchFinanceCurrency()
const remove = useDeleteCurrencyRate()
const deleting = ref<FinanceCurrencyRate | null>(null)
const failure = ref('')

async function deactivate() {
  const currency = props.record.currency
  if (!currency) return
  failure.value = ''
  try {
    await patch.mutateAsync({ code: currency.code, body: { active: false, expected_active: currency.active } })
    props.record.deactivating = false
  } catch (cause) {
    failure.value = currencyErrorMessage(cause, t)
  }
}
async function confirmDelete() {
  const rate = deleting.value
  if (!rate) return
  failure.value = ''
  try {
    await remove.mutateAsync(rate.id)
    deleting.value = null
  } catch (cause) {
    failure.value = currencyErrorMessage(cause, t)
  }
}

const rateLabel = (rate: number) => t('financeCurrency.rates.equation', { code: props.record.code, rate: formatRate(rate), company: props.record.companyCurrency })
const editTo = (rate: FinanceCurrencyRate) => ({ path: `${ownPath.value}/rates/${rate.id}/edit`, query: { date: rate.date, returnTo: route.fullPath } })
const actions = (rate: FinanceCurrencyRate): RowAction[] => [
  { label: t('financeCurrency.rates.edit'), icon: 'i-lucide-pencil', to: editTo(rate) },
  { label: t('financeCurrency.rates.delete'), icon: 'i-lucide-trash-2', destructive: true, onSelect: () => { deleting.value = rate } },
]
const columns = computed<TableColumn<FinanceCurrencyRate>[]>(() => [
  { id: 'date', header: t('financeCurrency.rates.columns.date') },
  { id: 'rate', header: t('financeCurrency.rates.columns.rate'), meta: { class: { th: 'text-end', td: 'text-end' } } },
  { id: 'scope', header: t('financeCurrency.rates.columns.scope') },
  ...(canManage.value ? [{ id: 'actions', header: () => h('span', { class: 'sr-only' }, t('app.actions')), meta: { class: { th: 'w-0', td: 'w-0 text-end' } } }] : []),
])
function setDate(key: 'date_from' | 'date_to', value: string | null) {
  void update({ [key]: value ?? undefined, page: undefined })
}
</script>

<template>
  <div v-if="record.currency" class="liwan-page-stack">
    <SharedRecordHero icon="i-lucide-banknote" :tone="record.currency.active ? 'info' : 'neutral'" data-testid="finance-currency-hero">
      <template #title><bdi dir="ltr">{{ record.currency.code }}</bdi> · {{ record.currency.name }} <bdi dir="ltr" class="text-muted">{{ record.currency.symbol }}</bdi></template>
      <template #meta>
        <span v-if="record.currency.is_company_currency">{{ t('financeCurrency.record.companyHint') }}</span>
        <span v-else-if="record.currency.latest_rate" data-testid="finance-currency-latest">{{ t('financeCurrency.record.latest', { date: record.currency.latest_rate.date }) }} <bdi dir="ltr" class="tabular-nums">{{ rateLabel(record.currency.latest_rate.rate) }}</bdi></span>
        <span v-else>{{ t('financeCurrency.record.noRate') }}</span>
      </template>
    </SharedRecordHero>

    <UAlert v-if="record.message || failure" role="alert" color="error" variant="subtle" :title="record.message || failure" data-testid="finance-currency-error" />
    <SharedInlineConfirm
      v-if="record.deactivating"
      color="warning"
      :title="t('financeCurrency.record.deactivateTitle', { code: record.currency.code })"
      :description="t('financeCurrency.record.deactivateHint')"
      :confirm-label="t('financeCurrency.record.deactivate')"
      :pending="patch.isPending.value"
      @confirm="deactivate"
      @cancel="record.deactivating = false"
    />
    <SharedInlineConfirm
      v-if="deleting"
      :title="t('financeCurrency.rates.deleteTitle', { date: deleting.date })"
      :description="t('financeCurrency.rates.deleteHint')"
      :confirm-label="t('financeCurrency.rates.delete')"
      :pending="remove.isPending.value"
      @confirm="confirmDelete"
      @cancel="deleting = null"
    />

    <SharedListCard v-if="!record.currency.is_company_currency" data-testid="finance-currency-rates">
      <template #filters>
        <SharedFilterBar embedded class="w-full" :active-count="activeCount" :default-open="activeCount > 0" :disabled="!hydrated" @clear="update({ date_from: undefined, date_to: undefined, page: undefined })">
          <SharedFilterField :label="t('financeCurrency.rates.filters.dateFrom')" for="finance-rates-filter-from">
            <SharedDateField id="finance-rates-filter-from" :model-value="filters.dateFrom" :max-value="filters.dateTo" :disabled="!hydrated" @update:model-value="setDate('date_from', $event)" />
          </SharedFilterField>
          <SharedFilterField :label="t('financeCurrency.rates.filters.dateTo')" for="finance-rates-filter-to">
            <SharedDateField id="finance-rates-filter-to" :model-value="filters.dateTo" :min-value="filters.dateFrom" :disabled="!hydrated" @update:model-value="setDate('date_to', $event)" />
          </SharedFilterField>
        </SharedFilterBar>
      </template>
      <SharedPageState :error="rates.error.value" :keep-content="items.length > 0" @retry="rates.refetch">
        <SharedEmptyState v-if="showEmpty" :icon="activeCount ? 'i-lucide-filter-x' : 'i-lucide-chart-line'" class="m-(--liwan-card-pad-dense)" :title="t(activeCount ? 'app.noResults' : 'financeCurrency.rates.empty')" />
        <div v-else class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,560px)]">
          <SharedDataTable bare :rows="items" :columns="columns" row-key="id" :loading="rates.isPending.value" :caption="t('financeCurrency.rates.title')">
            <template #date-cell="{ row }"><bdi class="tabular-nums" :data-testid="`finance-rate-row-${row.original.id}`">{{ row.original.date }}</bdi></template>
            <template #rate-cell="{ row }"><bdi class="tabular-nums" dir="ltr">{{ formatRate(row.original.rate) }}</bdi></template>
            <template #scope-cell="{ row }"><SharedStatusBadge size="sm" :tone="rateEditable(row.original) ? 'neutral' : 'info'" :label="t(`financeCurrency.rates.scopes.${rateEditable(row.original) ? 'company' : 'global'}`)" /></template>
            <template #actions-cell="{ row }">
              <SharedRowActions v-if="rateEditable(row.original)" :actions="actions(row.original)" :label="t('financeCurrency.rates.actionsNamed', { date: row.original.date })" :disabled="!hydrated || deleting !== null" />
            </template>
            <template #mobile-row="{ row }">
              <div class="flex min-w-0 items-center justify-between gap-2">
                <div class="flex min-w-0 flex-col gap-1">
                  <bdi class="font-semibold tabular-nums text-highlighted">{{ row.date }}</bdi>
                  <bdi class="text-sm tabular-nums" dir="ltr">{{ rateLabel(row.rate) }}</bdi>
                </div>
                <SharedRowActions v-if="canManage && rateEditable(row)" :actions="actions(row)" :label="t('financeCurrency.rates.actionsNamed', { date: row.date })" :disabled="!hydrated || deleting !== null" />
              </div>
            </template>
          </SharedDataTable>
        </div>
      </SharedPageState>
      <template v-if="rates.data.value && !showEmpty" #footer>
        <SharedListFooter :count-label="t('financeCurrency.rates.footer', { shown: items.length, total }, total)" :page="filters.page" :pages="pages" :disabled="!hydrated || rates.isFetching.value" count-test-id="finance-currency-rates-count" @update:page="value => update({ page: value > 1 ? String(value) : undefined })" />
      </template>
    </SharedListCard>
  </div>
</template>
