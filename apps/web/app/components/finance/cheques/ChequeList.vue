<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceCheque } from '@liwan/contracts'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { useFinanceCheques } from '@/composables/finance/useFinanceCheques'
import { useRouteListFilters } from '@/composables/useRouteListFilters'
import { listReturnTo } from '../invoices/listLocation'
import Money from '../invoices/Money.vue'
import PartnerPicker from '../invoices/PartnerPicker.vue'
import {
  CHEQUE_DIRECTIONS,
  CHEQUE_PAGE_SIZE,
  CHEQUE_STATUSES,
  CHEQUE_STATUS_TONE,
  CHEQUES_PATH,
  chequeActiveFilterCount,
  chequeFiltersFromQuery,
  chequeListParams,
  chequeTitle,
} from './chequeModel'

const props = defineProps<{ background?: boolean }>()
const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const allowed = computed(() => can('finance.payments.read'))
const { hydrated, filterQuery, search, update } = useRouteListFilters({
  background: () => props.background,
  fallbackPath: () => CHEQUES_PATH,
  safeReturnTo: listReturnTo(CHEQUES_PATH),
})
const filters = computed(() => chequeFiltersFromQuery(filterQuery.value))
const activeCount = computed(() => chequeActiveFilterCount(filters.value))
const query = useFinanceCheques(() => chequeListParams(filters.value), allowed)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / CHEQUE_PAGE_SIZE)))
const showEmpty = computed(() => !query.isPending.value && !query.error.value && items.value.length === 0)
const directionItems = computed(() => [{ value: 'all', label: t('financeCheques.allDirections') }, ...CHEQUE_DIRECTIONS.map(value => ({ value, label: t(`financeCheques.directions.${value}`) }))])
const statusItems = computed(() => [{ value: 'all', label: t('financeDocuments.filters.allStates') }, ...CHEQUE_STATUSES.map(value => ({ value, label: t(`financeCheques.statuses.${value}`) }))])
const choose = (key: string) => (value: unknown) => update({ [key]: value === 'all' || value === false ? undefined : String(value), page: undefined })
function clearFilters() {
  search.value = ''
  void update({ q: undefined, payment_type: undefined, cheque_status: undefined, partner_id: undefined, date_from: undefined, date_to: undefined, maturity_from: undefined, maturity_to: undefined, postdated: undefined, page: undefined })
}
const recordTo = (cheque: FinanceCheque) => ({ path: `${CHEQUES_PATH}/${cheque.id}`, query: { returnTo: route.fullPath } })
const label = (cheque: FinanceCheque) => chequeTitle(cheque, t('financeCheques.draftNumber'))
const columns = computed<TableColumn<FinanceCheque>[]>(() => [
  { id: 'record_number', header: () => recordNumberHeader(t), meta: { class: { th: 'w-[48px] min-w-[48px] px-2', td: 'w-[48px] min-w-[48px] px-2' } } },
  { id: 'number', header: t('financeCheques.columns.number') },
  { id: 'partner', header: t('financeCheques.columns.partner'), cell: ({ row }) => row.original.partner?.name ?? '—' },
  { id: 'status', header: t('financeCheques.columns.status') },
  { id: 'maturity', header: t('financeCheques.columns.maturity'), cell: ({ row }) => row.original.maturity_date ?? '—' },
  { id: 'amount', header: t('financeCheques.columns.amount'), meta: { class: { th: 'text-end', td: 'text-end' } } },
])
</script>

<template>
  <SharedListCard
    v-model:search="search"
    :title="t('financeCheques.listTitle')"
    :search-label="t('financeCheques.search')"
    :active-count="activeCount"
    :clear-label="t('financeDocuments.filters.clear')"
    data-testid="finance-cheque-list"
    @clear="clearFilters"
  >
    <template #filters>
      <USelect :model-value="filters.paymentType ?? 'all'" :items="directionItems" :aria-label="t('financeCheques.form.direction')" class="w-40" :disabled="!hydrated" @update:model-value="choose('payment_type')" />
      <USelect :model-value="filters.status ?? 'all'" :items="statusItems" :aria-label="t('financeCheques.columns.status')" class="w-40" :disabled="!hydrated" @update:model-value="choose('cheque_status')" />
      <PartnerPicker :model-value="filters.partnerId" kind="any" :aria-label="t('financeCheques.columns.partner')" @update:model-value="value => update({ partner_id: value ? String(value) : undefined, page: undefined })" />
      <USwitch :model-value="filters.postdated" :label="t('financeCheques.filters.postdated')" :disabled="!hydrated" data-testid="finance-cheque-postdated" @update:model-value="value => update({ postdated: value ? 'true' : undefined, page: undefined })" />
    </template>
    <SharedPageState
      empty-icon="i-lucide-banknote"
      :loading="query.isPending.value"
      :error="query.error.value"
      :empty="showEmpty"
      :empty-title="t('financeCheques.empty')"
      @retry="query.refetch()"
    >
      <SharedDataTable bare :columns="columns" :rows="items" row-key="id">
        <template #status-cell="{ row }">
          <SharedStatusBadge size="sm" :tone="CHEQUE_STATUS_TONE[row.original.cheque_status]" :label="t(`financeCheques.statuses.${row.original.cheque_status}`)" />
        </template>
        <template #amount-cell="{ row }">
          <Money :amount="row.original.amount" :currency="row.original.currency" />
        </template>
        <template #number-cell="{ row }">
          <NuxtLink class="font-medium text-highlighted" :to="recordTo(row.original)"><bdi>{{ label(row.original) }}</bdi></NuxtLink>
        </template>
        <template #mobile-row="{ row }">
          <div class="flex items-center justify-between gap-3">
            <NuxtLink class="font-medium text-highlighted" :to="recordTo(row)"><bdi>{{ label(row) }}</bdi></NuxtLink>
            <Money :amount="row.amount" :currency="row.currency" />
          </div>
        </template>
      </SharedDataTable>
      <SharedListFooter v-if="pages > 1" :count-label="t('financeDocuments.countTag', { count: total }, total)" :page="filters.page" :pages="pages" @update:page="page => update({ page: page > 1 ? String(page) : undefined })" />
    </SharedPageState>
  </SharedListCard>
</template>
