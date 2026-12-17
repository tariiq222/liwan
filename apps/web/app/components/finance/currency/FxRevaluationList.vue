<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FxRevaluation } from '@liwan/contracts'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { useFinanceFxRevaluations } from '@/composables/finance/useFinanceFxRevaluations'
import { useRouteListFilters } from '@/composables/useRouteListFilters'
import { listReturnTo, useListLocation } from '../invoices/listLocation'
import Money from '../invoices/Money.vue'
import { FX_PAGE_SIZE, FX_REVALUATIONS_PATH, FX_STATE_TONE, fxRevaluationPath, pageOf } from './currencyModel'

// The revaluation runs of the current company, newest first, with the page in the URL; amounts are in the company currency.
// `background` is the list behind the create panel: it reads its page from the panel's returnTo.
const props = defineProps<{ background?: boolean; createTo?: { path: string; query: Record<string, string> } }>()
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('finance.currency.read'))
const { hydrated, filterQuery, update } = useRouteListFilters({
  background: () => props.background,
  fallbackPath: () => FX_REVALUATIONS_PATH,
  safeReturnTo: listReturnTo(FX_REVALUATIONS_PATH),
})
const page = computed(() => pageOf(filterQuery.value.page, FX_PAGE_SIZE))
const query = useFinanceFxRevaluations(page, allowed)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / FX_PAGE_SIZE)))
const showEmpty = computed(() => !query.isPending.value && !query.error.value && items.value.length === 0)
const listLocation = useListLocation(FX_REVALUATIONS_PATH, props.background)
const recordTo = (run: FxRevaluation) => ({ path: fxRevaluationPath(run.id), query: { returnTo: listLocation.value } })

const end = { class: { th: 'text-end', td: 'text-end' } }
const columns = computed<TableColumn<FxRevaluation>[]>(() => [
  { id: 'record_number', header: () => recordNumberHeader(t), meta: { class: { th: 'w-[48px] min-w-[48px] px-2', td: 'w-[48px] min-w-[48px] px-2' } } },
  { id: 'date', header: t('financeCurrency.fx.columns.date'), meta: { title: true } },
  { id: 'state', header: t('financeCurrency.fx.columns.state') },
  { id: 'method', header: t('financeCurrency.fx.columns.method') },
  { id: 'reversal', header: t('financeCurrency.fx.columns.reversal') },
  { id: 'gain', header: t('financeCurrency.fx.columns.gain'), meta: end },
  { id: 'loss', header: t('financeCurrency.fx.columns.loss'), meta: end },
])
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('financeCurrency.forbidden')" />
  <SharedListCard v-else data-testid="finance-fx-revaluations">
    <SharedPageState :error="query.error.value" :keep-content="items.length > 0" @retry="query.refetch">
      <SharedEmptyState v-if="showEmpty" icon="i-lucide-arrow-left-right" class="m-(--liwan-card-pad-dense)" :title="t('financeCurrency.fx.empty')" :description="t('financeCurrency.fx.emptyHint')">
        <template v-if="createTo" #action>
          <UButton :to="createTo" icon="i-lucide-plus" :disabled="!hydrated" :label="t('financeCurrency.fx.new')" />
        </template>
      </SharedEmptyState>
      <div v-else class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,820px)]">
        <SharedDataTable bare :rows="items" :columns="columns" row-key="id" :row-to="recordTo" :loading="query.isPending.value" :caption="t('financeCurrency.fx.title')">
          <template #record_number-cell="{ row }"><SharedRecordNumber :value="row.original.id" /></template>
          <template #date-cell="{ row }">
            <NuxtLink :to="recordTo(row.original)" class="font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :data-testid="`finance-fx-row-${row.original.id}`" @click="!hydrated && $event.preventDefault()"><bdi class="tabular-nums">{{ row.original.date }}</bdi></NuxtLink>
          </template>
          <template #state-cell="{ row }">
            <span class="flex flex-wrap gap-1">
              <SharedStatusBadge size="sm" :tone="FX_STATE_TONE[row.original.state]" :label="t(`financeCurrency.fx.states.${row.original.state}`)" />
              <SharedStatusBadge v-if="row.original.stale" size="sm" tone="warning" icon="i-lucide-triangle-alert" :label="t('financeCurrency.fx.stale')" />
            </span>
          </template>
          <template #method-cell="{ row }">{{ t(`finance.sections.currency.method.options.${row.original.method}`) }}</template>
          <template #reversal-cell="{ row }">{{ t(`finance.sections.currency.reversal.options.${row.original.reversal}`) }}</template>
          <template #gain-cell="{ row }"><Money :amount="row.original.gain" /></template>
          <template #loss-cell="{ row }"><Money :amount="row.original.loss" /></template>
          <template #mobile-row="{ row }">
            <NuxtLink :to="recordTo(row)" class="flex min-w-0 flex-col gap-2">
              <span class="flex items-center justify-between gap-2">
                <bdi class="font-semibold tabular-nums text-highlighted">{{ row.date }}</bdi>
                <SharedStatusBadge size="sm" :tone="row.stale ? 'warning' : FX_STATE_TONE[row.state]" :label="row.stale ? t('financeCurrency.fx.stale') : t(`financeCurrency.fx.states.${row.state}`)" />
              </span>
              <span class="flex items-center justify-between gap-2 text-sm">
                <span>{{ t('financeCurrency.fx.columns.gain') }} <Money :amount="row.gain" /></span>
                <span>{{ t('financeCurrency.fx.columns.loss') }} <Money :amount="row.loss" /></span>
              </span>
            </NuxtLink>
          </template>
        </SharedDataTable>
      </div>
    </SharedPageState>
    <template v-if="query.data.value && !showEmpty" #footer>
      <SharedListFooter :count-label="t('financeCurrency.fx.footer', { shown: items.length, total }, total)" :page="Math.floor(page.offset / FX_PAGE_SIZE) + 1" :pages="pages" :disabled="!hydrated || query.isFetching.value" count-test-id="finance-fx-count" @update:page="value => update({ page: value > 1 ? String(value) : undefined })" />
    </template>
  </SharedListCard>
</template>
