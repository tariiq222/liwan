<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceChequeDeposit } from '@liwan/contracts'
import { useFinanceChequeDeposits } from '@/composables/finance/useFinanceCheques'
import { useRouteListFilters } from '@/composables/useRouteListFilters'
import { listReturnTo } from '@/components/finance/invoices/listLocation'
import Money from '@/components/finance/invoices/Money.vue'
import { CHEQUE_DEPOSITS_PATH, CHEQUE_PAGE_SIZE, DEPOSIT_STATE_TONE } from '@/components/finance/cheques/chequeModel'
import { depositActiveFilterCount, depositFiltersFromQuery, depositListParams } from '@/components/finance/cheques/chequeDepositModel'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const allowed = computed(() => can('finance.payments.read'))
const { hydrated, search, update, filterQuery } = useRouteListFilters({ fallbackPath: () => CHEQUE_DEPOSITS_PATH, safeReturnTo: listReturnTo(CHEQUE_DEPOSITS_PATH) })
const filters = computed(() => depositFiltersFromQuery(filterQuery.value))
const query = useFinanceChequeDeposits(() => depositListParams(filters.value), allowed)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const createTo = computed(() => can('finance.payments.manage') ? { path: `${CHEQUE_DEPOSITS_PATH}/new`, query: { returnTo: route.fullPath } } : undefined)
const recordTo = (row: FinanceChequeDeposit) => ({ path: `${CHEQUE_DEPOSITS_PATH}/${row.id}`, query: { returnTo: route.fullPath } })
const columns = computed<TableColumn<FinanceChequeDeposit>[]>(() => [
  { id: 'name', header: t('financeCheques.deposits.columns.name') },
  { id: 'date', header: t('financeCheques.deposits.date'), cell: ({ row }) => row.original.deposit_date },
  { id: 'state', header: t('financeCheques.columns.status') },
  { id: 'count', header: t('financeCheques.deposits.columns.count'), cell: ({ row }) => String(row.original.check_count) },
  { id: 'amount', header: t('financeCheques.columns.amount') },
])
</script>

<template>
  <SharedListPage
    :title="t('financeCheques.deposits.title')"
    :back-to="'/finance/cheques'"
    :create-to="createTo"
    :create-label="t('financeCheques.deposits.new')"
    create-test-id="finance-cheque-deposit-new"
    :tags="query.data.value ? [{ label: t('financeDocuments.countTag', { count: total }, total), kind: 'count' }] : []"
  >
    <SharedListCard v-model:search="search" :title="t('financeCheques.deposits.listTitle')" :search-label="t('financeCheques.search')" :active-count="depositActiveFilterCount(filters)" :clear-label="t('financeDocuments.filters.clear')" data-testid="finance-cheque-deposit-list" @clear="search = ''; update({ q: undefined, state: undefined, page: undefined })">
      <SharedPageState empty-icon="i-lucide-layers" :loading="query.isPending.value" :error="query.error.value" :empty="!query.isPending.value && !items.length" :empty-title="t('financeCheques.deposits.empty')" @retry="query.refetch()">
        <SharedDataTable bare :columns="columns" :rows="items" row-key="id">
          <template #name-cell="{ row }">
            <NuxtLink class="font-medium text-highlighted" :to="recordTo(row.original)"><bdi>{{ row.original.name }}</bdi></NuxtLink>
          </template>
          <template #state-cell="{ row }">
            <SharedStatusBadge size="sm" :tone="DEPOSIT_STATE_TONE[row.original.state]" :label="t(`financeCheques.deposits.states.${row.original.state}`)" />
          </template>
          <template #amount-cell="{ row }">
            <Money :amount="row.original.total_amount" :currency="row.original.currency" />
          </template>
          <template #mobile-row="{ row }">
            <div class="flex items-center justify-between gap-3">
              <NuxtLink class="font-medium text-highlighted" :to="recordTo(row)"><bdi>{{ row.name }}</bdi></NuxtLink>
              <Money :amount="row.total_amount" :currency="row.currency" />
            </div>
          </template>
        </SharedDataTable>
        <SharedListFooter v-if="Math.ceil(total / CHEQUE_PAGE_SIZE) > 1" :count-label="t('financeDocuments.countTag', { count: total }, total)" :page="filters.page" :pages="Math.ceil(total / CHEQUE_PAGE_SIZE)" :disabled="!hydrated" @update:page="page => update({ page: page > 1 ? String(page) : undefined })" />
      </SharedPageState>
    </SharedListCard>
  </SharedListPage>
</template>
