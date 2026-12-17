<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceCheque } from '@liwan/contracts'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { useFinanceCheques } from '@/composables/finance/useFinanceCheques'
import { useFinancePartner } from '@/composables/finance/useFinancePartners'
import { useRouteListFilters } from '@/composables/useRouteListFilters'
import { listReturnTo, useListLocation } from '../invoices/listLocation'
import Money from '../invoices/Money.vue'
import PartnerPicker from '../invoices/PartnerPicker.vue'
import {
  CHEQUE_DIRECTIONS,
  CHEQUE_PAGE_SIZE,
  CHEQUE_STATUSES,
  CHEQUE_STATUS_TONE,
  CHEQUE_TIMINGS,
  CHEQUES_PATH,
  chequeActiveFilterCount,
  chequeFiltersFromQuery,
  chequeListParams,
  chequeTimingOf,
  chequeTimingQuery,
  chequeTitle,
  type ChequeTiming,
} from './chequeModel'

// The card of the cheques list: filters in the URL (direction, status, timing, partner, payment and maturity ranges,
// search), the table and its pager. The page owns the SharedListPage shell, heading and KPI strip (useChequeListPage).
// `background` is the list behind the create panel: it reads its filters from the panel's returnTo.
const props = defineProps<{ background?: boolean }>()
const { t } = useI18n()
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
const partner = useFinancePartner(() => filters.value.partnerId)
const location = useListLocation(CHEQUES_PATH, props.background)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / CHEQUE_PAGE_SIZE)))
const showEmpty = computed(() => !query.isPending.value && !query.error.value && items.value.length === 0)
const createTo = computed(() => can('finance.payments.manage') && !props.background ? { path: `${CHEQUES_PATH}/new`, query: { returnTo: location.value } } : undefined)

const directionItems = computed(() => [{ value: 'all', label: t('financeCheques.allDirections') }, ...CHEQUE_DIRECTIONS.map(value => ({ value, label: t(`financeCheques.directions.${value}`) }))])
const statusItems = computed(() => [{ value: 'all', label: t('financeDocuments.filters.allStates') }, ...CHEQUE_STATUSES.map(value => ({ value, label: t(`financeCheques.statuses.${value}`) }))])
const timingItems = computed(() => CHEQUE_TIMINGS.map(value => ({ value, label: t(`financeCheques.timings.${value}`) })))
const openByDefault = computed(() => !!filters.value.status || !!filters.value.partnerId || !!filters.value.dateFrom || !!filters.value.dateTo
  || !!filters.value.maturityFrom || !!filters.value.maturityTo || filters.value.postdated || filters.value.matured !== null)

function choose(key: 'payment_type' | 'cheque_status', value: unknown) {
  void update({ [key]: value === 'all' ? undefined : String(value), page: undefined })
}
function setTiming(value: unknown) {
  const timing = value as ChequeTiming
  void update({ postdated: undefined, matured: undefined, ...chequeTimingQuery(timing), page: undefined })
}
function setPartner(value: number | null) {
  void update({ partner_id: value ? String(value) : undefined, page: undefined })
}
function setDate(key: 'date_from' | 'date_to' | 'maturity_from' | 'maturity_to', value: string | null) {
  void update({ [key]: value ?? undefined, page: undefined })
}
function clearFilters() {
  search.value = ''
  void update({
    q: undefined, payment_type: undefined, cheque_status: undefined, partner_id: undefined,
    date_from: undefined, date_to: undefined, maturity_from: undefined, maturity_to: undefined,
    postdated: undefined, matured: undefined, page: undefined,
  })
}

const recordTo = (cheque: FinanceCheque) => ({ path: `${CHEQUES_PATH}/${cheque.id}`, query: { returnTo: location.value } })
const label = (cheque: FinanceCheque) => chequeTitle(cheque, t('financeCheques.draftNumber'))
const columns = computed<TableColumn<FinanceCheque>[]>(() => [
  { id: 'record_number', header: () => recordNumberHeader(t), meta: { class: { th: 'w-[48px] min-w-[48px] px-2', td: 'w-[48px] min-w-[48px] px-2' } } },
  { id: 'number', header: t('financeCheques.columns.number') },
  { id: 'partner', header: t('financeCheques.columns.partner') },
  { id: 'direction', header: t('financeCheques.form.direction'), cell: ({ row }) => t(`financeCheques.directions.${row.original.payment_type}`) },
  { id: 'status', header: t('financeCheques.columns.status') },
  { id: 'maturity', header: t('financeCheques.columns.maturity') },
  { id: 'amount', header: t('financeCheques.columns.amount'), meta: { class: { th: 'text-end', td: 'text-end' } } },
])
</script>

<template>
  <SharedListCard data-testid="finance-cheque-list">
    <template #filters>
      <SharedFilterBar embedded class="w-full" :active-count="activeCount" :default-open="openByDefault" :disabled="!hydrated" @clear="clearFilters">
        <template #search>
          <form @submit.prevent="update({ q: search.trim() || undefined, page: undefined })">
            <UInput v-model="search" class="w-full" icon="i-lucide-search" :placeholder="t('financeCheques.search')" :aria-label="t('financeCheques.search')" :disabled="!hydrated" />
          </form>
        </template>
        <SharedFilterField :label="t('financeCheques.form.direction')" for="finance-cheque-filter-direction">
          <USelect id="finance-cheque-filter-direction" class="w-full md:w-40" :model-value="filters.paymentType ?? 'all'" :items="directionItems" :disabled="!hydrated" @update:model-value="choose('payment_type', $event)" />
        </SharedFilterField>
        <SharedFilterField :label="t('financeCheques.columns.status')" for="finance-cheque-filter-status">
          <USelect id="finance-cheque-filter-status" class="w-full md:w-40" :model-value="filters.status ?? 'all'" :items="statusItems" :disabled="!hydrated" @update:model-value="choose('cheque_status', $event)" />
        </SharedFilterField>
        <SharedFilterField :label="t('financeCheques.filters.timing')" for="finance-cheque-filter-timing">
          <USelect id="finance-cheque-filter-timing" class="w-full md:w-44" :model-value="chequeTimingOf(filters)" :items="timingItems" :disabled="!hydrated" @update:model-value="setTiming" />
        </SharedFilterField>
        <SharedFilterField :label="t('financeCheques.columns.partner')" for="finance-cheque-filter-partner">
          <PartnerPicker id="finance-cheque-filter-partner" class="md:w-56" :model-value="filters.partnerId" kind="any" :known="partner.data.value ? { id: partner.data.value.id, name: partner.data.value.name } : null" :placeholder="t('financeCheques.filters.anyPartner')" :ui="{ placeholder: 'text-highlighted' }" @update:model-value="setPartner" />
        </SharedFilterField>
        <SharedFilterField :label="t('financeCheques.filters.dateFrom')" for="finance-cheque-filter-date-from">
          <SharedDateField id="finance-cheque-filter-date-from" :model-value="filters.dateFrom" :max-value="filters.dateTo" :disabled="!hydrated" @update:model-value="setDate('date_from', $event)" />
        </SharedFilterField>
        <SharedFilterField :label="t('financeCheques.filters.dateTo')" for="finance-cheque-filter-date-to">
          <SharedDateField id="finance-cheque-filter-date-to" :model-value="filters.dateTo" :min-value="filters.dateFrom" :disabled="!hydrated" @update:model-value="setDate('date_to', $event)" />
        </SharedFilterField>
        <SharedFilterField :label="t('financeCheques.filters.maturityFrom')" for="finance-cheque-filter-maturity-from">
          <SharedDateField id="finance-cheque-filter-maturity-from" :model-value="filters.maturityFrom" :max-value="filters.maturityTo" :disabled="!hydrated" @update:model-value="setDate('maturity_from', $event)" />
        </SharedFilterField>
        <SharedFilterField :label="t('financeCheques.filters.maturityTo')" for="finance-cheque-filter-maturity-to">
          <SharedDateField id="finance-cheque-filter-maturity-to" :model-value="filters.maturityTo" :min-value="filters.maturityFrom" :disabled="!hydrated" @update:model-value="setDate('maturity_to', $event)" />
        </SharedFilterField>
      </SharedFilterBar>
    </template>
    <SharedPageState :error="query.error.value" :keep-content="items.length > 0" @retry="query.refetch">
      <SharedEmptyState v-if="showEmpty" class="m-(--liwan-card-pad-dense)" :icon="activeCount ? 'i-lucide-filter-x' : 'i-lucide-banknote'" :title="t(activeCount ? 'app.noResults' : 'financeCheques.empty')">
        <template v-if="activeCount" #action>
          <UButton color="neutral" variant="outline" size="sm" :disabled="!hydrated" :label="t('financeDocuments.filters.clear')" @click="clearFilters" />
        </template>
        <template v-else-if="createTo" #action>
          <UButton :to="createTo" icon="i-lucide-plus" :disabled="!hydrated" :label="t('financeCheques.new')" />
        </template>
      </SharedEmptyState>
      <div v-else class="min-w-0">
        <SharedDataTable bare fill-title :rows="items" :columns="columns" row-key="id" :row-to="recordTo" :loading="query.isPending.value" :caption="t('financeCheques.listTitle')">
          <template #record_number-cell="{ row }"><SharedRecordNumber :value="row.original.id" /></template>
          <template #number-cell="{ row }">
            <NuxtLink class="font-medium text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :to="recordTo(row.original)" :data-testid="`finance-cheque-row-${row.original.id}`" @click="!hydrated && $event.preventDefault()"><bdi>{{ label(row.original) }}</bdi></NuxtLink>
          </template>
          <template #partner-cell="{ row }"><span class="block truncate" :title="row.original.partner?.name">{{ row.original.partner?.name ?? t('app.notAvailable') }}</span></template>
          <template #status-cell="{ row }">
            <SharedStatusBadge size="sm" :tone="CHEQUE_STATUS_TONE[row.original.cheque_status]" :label="t(`financeCheques.statuses.${row.original.cheque_status}`)" />
          </template>
          <template #maturity-cell="{ row }">
            <bdi v-if="row.original.maturity_date" dir="ltr" class="tabular-nums">{{ row.original.maturity_date }}</bdi>
            <span v-else class="text-muted">{{ t('app.notAvailable') }}</span>
          </template>
          <template #amount-cell="{ row }"><Money :amount="row.original.amount" :currency="row.original.currency" /></template>
          <template #mobile-row="{ row }">
            <NuxtLink :to="recordTo(row)" class="flex min-w-0 flex-col gap-2">
              <span class="flex items-center justify-between gap-2">
                <span class="min-w-0 truncate font-semibold text-highlighted"><bdi>{{ label(row) }}</bdi></span>
                <SharedStatusBadge size="sm" :tone="CHEQUE_STATUS_TONE[row.cheque_status]" :label="t(`financeCheques.statuses.${row.cheque_status}`)" />
              </span>
              <span class="truncate text-sm text-muted">{{ row.partner?.name ?? t('app.notAvailable') }} · {{ t(`financeCheques.directions.${row.payment_type}`) }}</span>
              <span class="flex items-center justify-between gap-2 text-sm">
                <Money :amount="row.amount" :currency="row.currency" />
                <bdi v-if="row.maturity_date" dir="ltr" class="tabular-nums text-muted">{{ row.maturity_date }}</bdi>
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
</template>
