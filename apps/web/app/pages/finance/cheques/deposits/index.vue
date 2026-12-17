<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceChequeDeposit } from '@liwan/contracts'
import { useFinanceChequeDeposits } from '@/composables/finance/useFinanceCheques'
import { useRouteListFilters } from '@/composables/useRouteListFilters'
import { listReturnTo, useListLocation } from '@/components/finance/invoices/listLocation'
import Money from '@/components/finance/invoices/Money.vue'
import { CHEQUE_DEPOSITS_PATH, CHEQUE_PAGE_SIZE, DEPOSIT_STATE_TONE } from '@/components/finance/cheques/chequeModel'
import { depositActiveFilterCount, depositFiltersFromQuery, depositListParams } from '@/components/finance/cheques/chequeDepositModel'

const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('finance.payments.read'))
const { hydrated, search, update, filterQuery } = useRouteListFilters({ fallbackPath: () => CHEQUE_DEPOSITS_PATH, safeReturnTo: listReturnTo(CHEQUE_DEPOSITS_PATH) })
const filters = computed(() => depositFiltersFromQuery(filterQuery.value))
const activeCount = computed(() => depositActiveFilterCount(filters.value))
const query = useFinanceChequeDeposits(() => depositListParams(filters.value), allowed)
const location = useListLocation(CHEQUE_DEPOSITS_PATH, false)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / CHEQUE_PAGE_SIZE)))
const showEmpty = computed(() => !query.isPending.value && !query.error.value && items.value.length === 0)
const createTo = computed(() => can('finance.payments.manage') ? { path: `${CHEQUE_DEPOSITS_PATH}/new`, query: { returnTo: location.value } } : undefined)
const tags = computed(() => query.data.value ? [{ label: t('financeDocuments.countTag', { count: total.value }, total.value), kind: 'count' as const }] : [])
const stateItems = computed(() => [{ value: 'all', label: t('financeDocuments.filters.allStates') }, ...(['draft', 'done'] as const).map(state => ({ value: state, label: t(`financeCheques.deposits.states.${state}`) }))])
const recordTo = (row: FinanceChequeDeposit) => ({ path: `${CHEQUE_DEPOSITS_PATH}/${row.id}`, query: { returnTo: location.value } })

function setState(value: unknown) {
  void update({ state: value === 'all' ? undefined : String(value), page: undefined })
}
function setDate(key: 'date_from' | 'date_to', value: string | null) {
  void update({ [key]: value ?? undefined, page: undefined })
}
function clearFilters() {
  search.value = ''
  void update({ q: undefined, state: undefined, date_from: undefined, date_to: undefined, page: undefined })
}

const columns = computed<TableColumn<FinanceChequeDeposit>[]>(() => [
  { id: 'name', header: t('financeCheques.deposits.columns.name') },
  { id: 'date', header: t('financeCheques.deposits.date') },
  { id: 'journal', header: t('financeCheques.deposits.checkJournal') },
  { id: 'bank_journal', header: t('financeCheques.deposits.bankJournal') },
  { id: 'state', header: t('financeCheques.columns.status') },
  { id: 'count', header: t('financeCheques.deposits.columns.count'), meta: { class: { th: 'text-end', td: 'text-end' } } },
  { id: 'amount', header: t('financeCheques.columns.amount'), meta: { class: { th: 'text-end', td: 'text-end' } } },
])
</script>

<template>
  <SharedListPage
    :title="t('financeCheques.deposits.title')"
    :back-to="'/finance/cheques'"
    :create-to="createTo"
    :create-label="t('financeCheques.deposits.new')"
    create-test-id="finance-cheque-deposit-new"
    :tags="tags"
  >
    <SharedForbiddenState v-if="!allowed" :description="t('financeCheques.forbidden')" />
    <SharedListCard v-else data-testid="finance-cheque-deposit-list">
      <template #filters>
        <SharedFilterBar embedded class="w-full" :active-count="activeCount" :default-open="!!filters.state || !!filters.dateFrom || !!filters.dateTo" :disabled="!hydrated" @clear="clearFilters">
          <template #search>
            <form @submit.prevent="update({ q: search.trim() || undefined, page: undefined })">
              <UInput v-model="search" class="w-full" icon="i-lucide-search" :placeholder="t('financeCheques.search')" :aria-label="t('financeCheques.search')" :disabled="!hydrated" />
            </form>
          </template>
          <SharedFilterField :label="t('financeCheques.columns.status')" for="finance-deposit-filter-state">
            <USelect id="finance-deposit-filter-state" class="w-full md:w-40" :model-value="filters.state ?? 'all'" :items="stateItems" :disabled="!hydrated" @update:model-value="setState" />
          </SharedFilterField>
          <SharedFilterField :label="t('financeCheques.filters.dateFrom')" for="finance-deposit-filter-from">
            <SharedDateField id="finance-deposit-filter-from" :model-value="filters.dateFrom" :max-value="filters.dateTo" :disabled="!hydrated" @update:model-value="setDate('date_from', $event)" />
          </SharedFilterField>
          <SharedFilterField :label="t('financeCheques.filters.dateTo')" for="finance-deposit-filter-to">
            <SharedDateField id="finance-deposit-filter-to" :model-value="filters.dateTo" :min-value="filters.dateFrom" :disabled="!hydrated" @update:model-value="setDate('date_to', $event)" />
          </SharedFilterField>
        </SharedFilterBar>
      </template>
      <SharedPageState :error="query.error.value" :keep-content="items.length > 0" @retry="query.refetch">
        <SharedEmptyState v-if="showEmpty" class="m-(--liwan-card-pad-dense)" :icon="activeCount ? 'i-lucide-filter-x' : 'i-lucide-layers'" :title="t(activeCount ? 'app.noResults' : 'financeCheques.deposits.empty')">
          <template v-if="activeCount" #action>
            <UButton color="neutral" variant="outline" size="sm" :disabled="!hydrated" :label="t('financeDocuments.filters.clear')" @click="clearFilters" />
          </template>
          <template v-else-if="createTo" #action>
            <UButton :to="createTo" icon="i-lucide-plus" :disabled="!hydrated" :label="t('financeCheques.deposits.new')" />
          </template>
        </SharedEmptyState>
        <div v-else class="min-w-0">
          <SharedDataTable bare fill-title :rows="items" :columns="columns" row-key="id" :row-to="recordTo" :loading="query.isPending.value" :caption="t('financeCheques.deposits.listTitle')">
            <template #name-cell="{ row }">
              <NuxtLink class="font-medium text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :to="recordTo(row.original)" :data-testid="`finance-cheque-deposit-row-${row.original.id}`" @click="!hydrated && $event.preventDefault()"><bdi>{{ row.original.name }}</bdi></NuxtLink>
            </template>
            <template #date-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ row.original.deposit_date }}</bdi></template>
            <template #journal-cell="{ row }"><bdi>{{ row.original.journal.name }}</bdi></template>
            <template #bank_journal-cell="{ row }"><bdi>{{ row.original.bank_journal.name }}</bdi></template>
            <template #state-cell="{ row }">
              <SharedStatusBadge size="sm" :tone="DEPOSIT_STATE_TONE[row.original.state]" :label="t(`financeCheques.deposits.states.${row.original.state}`)" />
            </template>
            <template #count-cell="{ row }"><span class="tabular-nums">{{ row.original.check_count }}</span></template>
            <template #amount-cell="{ row }"><Money :amount="row.original.total_amount" :currency="row.original.currency" /></template>
            <template #mobile-row="{ row }">
              <NuxtLink :to="recordTo(row)" class="flex min-w-0 flex-col gap-2">
                <span class="flex items-center justify-between gap-2">
                  <span class="min-w-0 truncate font-semibold text-highlighted"><bdi>{{ row.name }}</bdi></span>
                  <SharedStatusBadge size="sm" :tone="DEPOSIT_STATE_TONE[row.state]" :label="t(`financeCheques.deposits.states.${row.state}`)" />
                </span>
                <span class="truncate text-sm text-muted">{{ row.journal.name }} · {{ row.bank_journal.name }}</span>
                <span class="flex items-center justify-between gap-2 text-sm">
                  <Money :amount="row.total_amount" :currency="row.currency" />
                  <bdi dir="ltr" class="tabular-nums text-muted">{{ row.deposit_date }}</bdi>
                </span>
              </NuxtLink>
            </template>
          </SharedDataTable>
        </div>
      </SharedPageState>
      <template v-if="query.data.value && !showEmpty" #footer>
        <SharedListFooter :count-label="t('financeDocuments.countTag', { count: total }, total)" :page="filters.page" :pages="pages" :disabled="!hydrated || query.isFetching.value" @update:page="page => update({ page: page > 1 ? String(page) : undefined })" />
      </template>
    </SharedListCard>
  </SharedListPage>
</template>
