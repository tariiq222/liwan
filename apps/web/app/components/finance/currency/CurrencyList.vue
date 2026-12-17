<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceCurrency } from '@liwan/contracts'
import { useFinanceCurrencies } from '@/composables/finance/useFinanceCurrency'
import { useRouteListFilters } from '@/composables/useRouteListFilters'
import { listReturnTo, useListLocation } from '../invoices/listLocation'
import { activeFilterOf, CURRENCIES_PATH, currencyPath, filterCurrencies, formatRate } from './currencyModel'

// The currencies of the root company with their latest rate: a search over code, name and symbol and the active filter,
// both in the URL. The server returns every currency at once, so the search runs here.
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('finance.currency.read'))
const { hydrated, filterQuery, search, committedSearch, update } = useRouteListFilters({
  fallbackPath: () => CURRENCIES_PATH,
  safeReturnTo: listReturnTo(CURRENCIES_PATH),
})
const active = computed(() => activeFilterOf(filterQuery.value.active))
const query = useFinanceCurrencies(active, allowed)
const items = computed(() => filterCurrencies(query.data.value?.items ?? [], committedSearch.value))
const activeCount = computed(() => Number(active.value !== null) + Number(!!committedSearch.value))
const showEmpty = computed(() => !query.isPending.value && !query.error.value && items.value.length === 0)
const listLocation = useListLocation(CURRENCIES_PATH, false)
const recordTo = (currency: FinanceCurrency) => ({ path: currencyPath(currency.code), query: { returnTo: listLocation.value } })

const stateItems = computed(() => (['all', 'active', 'inactive'] as const).map(value => ({ value, label: t(`financeCurrency.filters.${value}`) })))
const stateValue = computed(() => active.value === null ? 'all' : active.value ? 'active' : 'inactive')
function setState(value: unknown) {
  void update({ active: value === 'active' ? 'true' : value === 'inactive' ? 'false' : undefined })
}
function clearFilters() {
  search.value = ''
  void update({ active: undefined, q: undefined })
}

const end = { class: { th: 'text-end', td: 'text-end' } }
const columns = computed<TableColumn<FinanceCurrency>[]>(() => [
  { id: 'code', header: t('financeCurrency.columns.code'), meta: { class: { th: 'w-24', td: 'w-24' } } },
  { id: 'name', header: t('financeCurrency.columns.name'), meta: { title: true } },
  { id: 'symbol', header: t('financeCurrency.columns.symbol') },
  { id: 'latest_date', header: t('financeCurrency.columns.latestDate') },
  { id: 'latest_rate', header: t('financeCurrency.columns.latestRate'), meta: end },
  { id: 'state', header: t('financeCurrency.columns.state') },
])
const dash = computed(() => t('app.notAvailable'))
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('financeCurrency.forbidden')" />
  <SharedListCard v-else data-testid="finance-currencies">
    <template #filters>
      <SharedFilterBar embedded class="w-full" :active-count="activeCount" :default-open="active !== null" :disabled="!hydrated" @clear="clearFilters">
        <template #search>
          <UInput v-model="search" class="w-full" icon="i-lucide-search" :placeholder="t('financeCurrency.filters.search')" :aria-label="t('financeCurrency.filters.search')" :disabled="!hydrated" data-testid="finance-currencies-search" />
        </template>
        <SharedFilterField :label="t('financeCurrency.filters.state')" for="finance-currencies-filter-state">
          <USelect id="finance-currencies-filter-state" class="w-full md:w-40" :model-value="stateValue" :items="stateItems" :disabled="!hydrated" @update:model-value="setState" />
        </SharedFilterField>
      </SharedFilterBar>
    </template>
    <SharedPageState :error="query.error.value" :keep-content="items.length > 0" @retry="query.refetch">
      <SharedEmptyState v-if="showEmpty" :icon="activeCount ? 'i-lucide-filter-x' : 'i-lucide-banknote'" class="m-(--liwan-card-pad-dense)" :title="t(activeCount ? 'app.noResults' : 'financeCurrency.empty')" />
      <div v-else class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,720px)]">
        <SharedDataTable bare :rows="items" :columns="columns" row-key="code" :row-to="recordTo" :loading="query.isPending.value" :caption="t('financeCurrency.title')">
          <template #code-cell="{ row }">
            <NuxtLink :to="recordTo(row.original)" class="font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :data-testid="`finance-currency-row-${row.original.code}`" @click="!hydrated && $event.preventDefault()"><bdi dir="ltr">{{ row.original.code }}</bdi></NuxtLink>
          </template>
          <template #name-cell="{ row }">{{ row.original.name }}</template>
          <template #symbol-cell="{ row }"><bdi dir="ltr">{{ row.original.symbol }}</bdi></template>
          <template #latest_date-cell="{ row }"><bdi class="tabular-nums">{{ row.original.latest_rate?.date ?? dash }}</bdi></template>
          <template #latest_rate-cell="{ row }"><bdi class="tabular-nums" dir="ltr">{{ row.original.latest_rate ? formatRate(row.original.latest_rate.rate) : dash }}</bdi></template>
          <template #state-cell="{ row }">
            <span class="flex flex-wrap gap-1">
              <SharedStatusBadge size="sm" :tone="row.original.active ? 'success' : 'neutral'" :label="t(`financeCurrency.states.${row.original.active ? 'active' : 'inactive'}`)" />
              <SharedStatusBadge v-if="row.original.is_company_currency" size="sm" tone="info" :label="t('financeCurrency.companyCurrency')" />
            </span>
          </template>
          <template #mobile-row="{ row }">
            <NuxtLink :to="recordTo(row)" class="flex min-w-0 flex-col gap-1">
              <span class="flex items-center justify-between gap-2">
                <span class="min-w-0 truncate font-semibold text-highlighted"><bdi dir="ltr">{{ row.code }}</bdi> {{ row.name }}</span>
                <SharedStatusBadge size="sm" :tone="row.active ? 'success' : 'neutral'" :label="t(`financeCurrency.states.${row.active ? 'active' : 'inactive'}`)" />
              </span>
              <span class="text-sm text-muted"><bdi class="tabular-nums" dir="ltr">{{ row.latest_rate ? `${formatRate(row.latest_rate.rate)} · ${row.latest_rate.date}` : dash }}</bdi></span>
            </NuxtLink>
          </template>
        </SharedDataTable>
      </div>
    </SharedPageState>
    <template v-if="query.data.value && !showEmpty" #footer>
      <SharedListFooter :count-label="t('financeCurrency.count', { count: items.length }, items.length)" :page="1" :pages="1" count-test-id="finance-currencies-count" />
    </template>
  </SharedListCard>
</template>
