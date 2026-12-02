<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { OperationRequestSummary } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { useOperationRequests, operationRequestListParams, type OperationScope } from '@/composables/operations/useOperations'
import { operationListLocation, safeOperationReturnTo, operationPurposeChoices, operationPurposeFromSelection, operationStateChoices, operationStateFromSelection } from '@/composables/operations/forms'
import { operationsStateTone } from '@/composables/operations/state'
import { useRouteListFilters } from '@/composables/useRouteListFilters'

// One of the three request lists (mine, pending my approval, monitoring) on the list template: a card with the search and
// the state filter in its header row (the shared pending and monitoring lists also filter by request type), a bare table and the result count with the pager. `background` is the list behind
// the create panel: it reads its filters from the panel's returnTo. The page owns the SharedListPage shell.
const props = defineProps<{ scope: OperationScope; personal?: boolean; background?: boolean }>()
const PAGE_SIZE = 20
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const timeZone = computed(() => me.value?.tz || 'UTC')
const path = computed(() => props.personal ? '/account/requests' : props.scope === 'mine' ? '/operations' : `/operations/${props.scope}`)
const { hydrated, filterQuery, page, search, committedSearch, update } = useRouteListFilters({ background: () => props.background, fallbackPath: () => path.value, safeReturnTo: safeOperationReturnTo })
const allowed = computed(() => can(props.scope === 'pending' ? 'operations.requests.read' : props.scope === 'monitoring' ? 'operations.monitoring.read' : 'operations.requests.read'))
// The pending queue is defined by its state on the server, so it offers no state filter; one source of truth.
const stateFilter = computed(() => props.scope !== 'pending')
const selectedState = computed(() => stateFilter.value ? operationStateFromSelection(filterQuery.value.state) : undefined)
const purposeFilter = computed(() => !props.personal && props.scope !== 'mine')
const selectedPurpose = computed(() => purposeFilter.value ? operationPurposeFromSelection(filterQuery.value.purpose) : undefined)
const params = computed(() => ({ ...operationRequestListParams(props.scope, props.personal, selectedPurpose.value), q: committedSearch.value || undefined, state: selectedState.value || undefined, limit: PAGE_SIZE, offset: (page.value - 1) * PAGE_SIZE }))
const query = useOperationRequests(params, allowed)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const backTo = computed(() => operationListLocation(path.value, route.query, route.hash))
const requestTo = (item: OperationRequestSummary) => ({ path: `${props.personal ? '/account/requests' : '/operations'}/${item.id}`, query: { returnTo: backTo.value } })
const stateItems = computed(() => operationStateChoices(t))
const purposeItems = computed(() => operationPurposeChoices(t))
const activeCount = computed(() => Number(!!committedSearch.value) + Number(!!selectedState.value) + Number(!!selectedPurpose.value))
const hasFilters = computed(() => activeCount.value > 0)
const createTo = computed(() => !props.background && props.scope === 'mine' && can('operations.requests.create')
  ? { path: props.personal ? '/account/requests/new' : '/operations/new', query: { returnTo: backTo.value } }
  : undefined)
const emptyTitle = computed(() => hasFilters.value
  ? t('app.noResults')
  : props.scope === 'pending'
    ? t('operations.emptyPending')
    : t('operations.emptyRequests'))
const emptyDescription = computed(() => hasFilters.value
  ? t('operations.emptyFilteredHint')
  : props.scope === 'pending'
    ? t('operations.emptyPendingHint')
    : props.scope === 'mine'
      ? t('operations.emptyMineHint')
      : t('operations.emptyMonitoringHint'))
function clearSearch() {
  search.value = ''
  void update({ q: undefined, page: undefined })
}
function clearFilters() {
  search.value = ''
  void update({ q: undefined, state: undefined, purpose: undefined, page: undefined })
}

const WIDTH = {
  number: 'w-[48px] min-w-[48px] px-2',
  title: 'min-w-[240px]',
  process: 'w-[18%] min-w-[160px]',
  requester: 'w-[152px] min-w-[152px]',
  state: 'w-[144px] min-w-[144px]',
  date: 'w-[128px] min-w-[128px]',
}
function column(id: string, header: TableColumn<OperationRequestSummary>['header'], width: string, fit = false, title = false): TableColumn<OperationRequestSummary> {
  const cell = fit ? 'whitespace-nowrap' : 'max-w-0 overflow-hidden text-ellipsis whitespace-nowrap'
  return { id, header, meta: { ...(title ? { title: true } : {}), class: { th: `text-start ${width}`, td: `${cell} ${width}` } } as TableColumn<OperationRequestSummary>['meta'] }
}
// The name carries `meta.title`: `SharedDataTable` measures the table's minimum from that column, and without it the
// record number's 48px stood in for the title and the table ran 91px past its card at 1440 (the last column needed a
// scroll inside the frame that is not meant to have one).
const columns = computed<TableColumn<OperationRequestSummary>[]>(() => [
  column('record_number', () => recordNumberHeader(t), WIDTH.number, true),
  column('name', t('operations.name'), WIDTH.title, false, true),
  column('process', t('operations.process'), WIDTH.process),
  ...(!props.personal ? [column('requester', t('operations.requester'), WIDTH.requester, true)] : []),
  column('state', t('operations.state'), WIDTH.state, true),
  column('created_at', t('operations.createdAt'), WIDTH.date, true),
])
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('operations.errors.forbidden')" />
  <SharedListCard v-else>
    <template #filters>
      <SharedFilterBar embedded class="w-full" :active-count="activeCount" :default-open="!!selectedState || !!selectedPurpose" :disabled="!hydrated" @clear="clearFilters">
        <template #search>
          <form @submit.prevent="update({ q: search.trim() || undefined, page: undefined })">
            <UInput v-model="search" class="w-full" icon="i-lucide-search" :placeholder="t('operations.searchRequests')" :aria-label="t('operations.searchRequests')" :disabled="!hydrated">
              <template v-if="search" #trailing>
                <UButton type="button" color="neutral" variant="ghost" size="xs" square icon="i-lucide-x" :aria-label="t('operations.clearSearch')" :disabled="!hydrated" @click="clearSearch" />
              </template>
            </UInput>
          </form>
        </template>
        <USelect v-if="stateFilter" class="w-full md:w-48" :model-value="selectedState ?? 'all'" :items="stateItems" :aria-label="t('operations.state')" :disabled="!hydrated" @update:model-value="value => update({ state: operationStateFromSelection(value), page: undefined })" />
        <USelect v-if="purposeFilter" class="w-full md:w-56" :model-value="selectedPurpose ?? 'all'" :items="purposeItems" :aria-label="t('operations.purpose')" :disabled="!hydrated" @update:model-value="value => update({ purpose: operationPurposeFromSelection(value), page: undefined })" />
      </SharedFilterBar>
    </template>
    <SharedPageState v-if="query.error.value" :error="query.error.value" @retry="query.refetch()" />
    <SharedEmptyState v-else-if="!query.isPending.value && !items.length" :icon="hasFilters ? 'i-lucide-filter-x' : scope === 'pending' ? 'i-lucide-check-circle-2' : 'i-lucide-files'" class="m-(--liwan-card-pad-dense)" :title="emptyTitle" :description="emptyDescription">
      <template v-if="hasFilters || createTo" #action>
        <UButton v-if="hasFilters" type="button" color="neutral" variant="outline" :disabled="!hydrated" :label="t('operations.clearFilters')" @click="clearFilters" />
        <UButton v-else-if="createTo" icon="i-lucide-plus" :disabled="!hydrated" :to="createTo" :label="t(personal ? 'operations.personal.new' : 'operations.newRequest')" />
      </template>
    </SharedEmptyState>
    <div v-else class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,792px)] [&_table]:table-fixed">
      <SharedDataTable bare :rows="items" :columns="columns" row-key="id" :row-to="requestTo" :loading="query.isPending.value" :caption="t(personal ? 'operations.personal.title' : `operations.nav.${scope}`)">
        <template #record_number-cell="{ row }"><SharedRecordNumber :value="row.original.id" /></template>
        <template #name-cell="{ row }">
          <NuxtLink :to="requestTo(row.original)" class="block min-w-0 truncate text-base font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :title="row.original.name" @click.stop>{{ row.original.name }}</NuxtLink>
        </template>
        <template #process-cell="{ row }"><span class="text-muted">{{ row.original.process.name }}</span></template>
        <template #requester-cell="{ row }">
          <span class="inline-flex min-w-0 items-center gap-2"><SharedPersonAvatar :people="[row.original.requester]" /><span class="min-w-0 truncate text-sm">{{ row.original.requester.name }}</span></span>
        </template>
        <template #state-cell="{ row }"><SharedStatusBadge :tone="operationsStateTone(row.original.state)" :label="t(`operations.states.${row.original.state}`)" /></template>
        <template #created_at-cell="{ row }"><time class="text-sm text-muted" :datetime="row.original.created_at">{{ formatDate(row.original.created_at, timeZone) }}</time></template>
        <template #mobile-row="{ row }">
          <NuxtLink :to="requestTo(row)" class="flex min-w-0 flex-col gap-2 rounded-control focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary">
            <span class="flex min-w-0 items-center gap-2"><SharedRecordNumber :value="row.id" /><span class="min-w-0 truncate font-semibold text-highlighted">{{ row.name }}</span></span>
            <span class="truncate text-sm text-muted">{{ row.process.name }} · {{ row.requester.name }}</span>
            <span class="flex items-center justify-between gap-2"><SharedStatusBadge :tone="operationsStateTone(row.state)" :label="t(`operations.states.${row.state}`)" /><time class="text-sm text-muted" :datetime="row.created_at">{{ formatDate(row.created_at, timeZone) }}</time></span>
          </NuxtLink>
        </template>
      </SharedDataTable>
    </div>
    <template v-if="!query.error.value && items.length" #footer>
      <SharedListFooter :count-label="t('operations.footer.results', { shown: items.length, total }, total)" :page="page" :pages="pages" :disabled="!hydrated || query.isFetching.value" @update:page="value => update({ page: String(value) })" />
    </template>
  </SharedListCard>
</template>
