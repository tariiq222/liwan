<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { RouteLocationRaw } from 'vue-router'
import type { CrmOpportunity } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import CrmCallButton from './CrmCallButton.vue'
import CrmOpportunityBoard from './CrmOpportunityBoard.vue'
import CrmOpportunityMoveSheet from './CrmOpportunityMoveSheet.vue'
import CrmSourceChip from './CrmSourceChip.vue'
import { useCrmBoardMove } from '@/composables/crm/useCrmBoardMove'
import { useCrmOpportunities, useCrmOpportunityActions } from '@/composables/crm/useOpportunities'
import { useCrmLostReasonChoices, useCrmPackageChoices, useCrmSourceChoices, useCrmStageChoices } from '@/composables/crm/useCrmLists'
import { useCrmTerms } from '@/composables/crm/useCrmTerms'
import { useRouteListFilters } from '@/composables/useRouteListFilters'
import { canWorkOpportunity } from '@/utils/crmBoardMove'
import { activeFilterCount, CRM_LIST_PATH, isCallDue, opportunityFilters, opportunityListLocation, relativeTime, safeCrmReturnTo } from '@/utils/crmOpportunity'

// The body of the opportunities page: one list card with the filter bar in its header row, then the stage board or the
// table, and the result count (with the table's pager) in its footer. `view` is the page's `?view=` choice. `createTo` (the page's create link) turns
// the end of every board column into an add tile. `background` is the list behind the create panel: it reads its
// filters from the panel's returnTo. The page owns the SharedListPage shell. A board move that needs input (the sold
// stage, the lost zone, the «move» action) asks in the move sheet; a plain stage move is sent at once.
const props = defineProps<{ view?: string; background?: boolean; createTo?: RouteLocationRaw }>()
const emit = defineEmits<{ 'update:total': [value: number | undefined] }>()
const PAGE_SIZE = 20
const BOARD_LIMIT = 200
const route = useRoute()
const { t, locale } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const { term } = useCrmTerms()
const timeZone = computed(() => me.value?.tz || 'UTC')
const { hydrated, filterQuery, page, search, update } = useRouteListFilters({ background: () => props.background, fallbackPath: () => CRM_LIST_PATH, safeReturnTo: safeCrmReturnTo })

const board = computed(() => props.view === 'board')
const filters = computed(() => opportunityFilters(filterQuery.value))
const params = computed(() => ({ ...filters.value, limit: board.value ? BOARD_LIMIT : PAGE_SIZE, offset: board.value ? 0 : (page.value - 1) * PAGE_SIZE }))
const query = useCrmOpportunities(params)
const stages = useCrmStageChoices()
const sources = useCrmSourceChoices()
const packages = useCrmPackageChoices()
const lostReasons = useCrmLostReasonChoices()
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
// A placeholder keeps the previous filter's rows while the next page loads, so its total is not this list's count.
const kpiTotal = computed(() => (query.isPlaceholderData.value ? undefined : query.data.value?.total))
watch(kpiTotal, value => emit('update:total', value), { immediate: true })
const pages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const count = computed(() => activeFilterCount(filterQuery.value))
const canAssign = computed(() => can('crm.leads.assign'))
const now = useState('crm-opportunity-list-now', () => Date.now())
onMounted(() => { now.value = Date.now() })
const toast = useToast()
const mover = useCrmBoardMove({ actions: useCrmOpportunityActions(), t, notify: (title, tone) => toast.add({ title, color: tone }) })
const canMove = (item: CrmOpportunity) => canWorkOpportunity(item, { work: can('crm.leads.work'), assign: canAssign.value, userId: me.value?.id })
const backTo = computed(() => opportunityListLocation(filterQuery.value, route.hash))
const recordTo = (item: CrmOpportunity) => ({ path: `${CRM_LIST_PATH}/${item.id}`, query: { returnTo: backTo.value } })

const ALL = 'all'
const stageItems = computed(() => [{ value: ALL, label: t('crm.opportunities.list.allStages') }, ...(stages.data.value?.items ?? []).map(stage => ({ value: String(stage.id), label: stage.name }))])
const sourceItems = computed(() => [{ value: ALL, label: t('crm.opportunities.list.allSources') }, ...(sources.data.value?.items ?? []).map(source => ({ value: String(source.id), label: source.name }))])
const statusItems = computed(() => ['open', 'won', 'lost', 'all'].map(value => ({ value, label: t(`crm.opportunities.list.status.${value}`) })))
const choice = (value: unknown) => (value === ALL || value === undefined || value === null ? undefined : String(value))
const agent = computed({
  get: () => filters.value.user_id ?? null,
  set: (value: number | number[] | null) => { void update({ user_id: typeof value === 'number' ? String(value) : undefined, page: undefined }) },
})
const flag = (key: 'due' | 'unassigned' | 'needs_manager') => computed({
  get: () => Boolean(filters.value[key]),
  set: (on: boolean) => { void update({ [key]: on ? '1' : undefined, page: undefined }) },
})
const due = flag('due')
const unassigned = flag('unassigned')
const needsManager = flag('needs_manager')
function clearFilters() {
  search.value = ''
  void update({ q: undefined, stage_id: undefined, source_id: undefined, user_id: undefined, due: undefined, unassigned: undefined, needs_manager: undefined, status: undefined, page: undefined })
}

const columns = computed<TableColumn<CrmOpportunity>[]>(() => [
  { id: 'contact', header: t('crm.opportunities.form.contact'), meta: { title: true, class: { th: 'text-start min-w-[200px]', td: 'max-w-0' } } as TableColumn<CrmOpportunity>['meta'] },
  { id: 'phone', header: t('crm.opportunities.cols.phone'), meta: { class: { th: 'text-start w-[150px]', td: 'whitespace-nowrap' } } as TableColumn<CrmOpportunity>['meta'] },
  { id: 'stage', header: t('crm.opportunities.cols.stage'), meta: { class: { th: 'text-start w-[140px]', td: 'whitespace-nowrap' } } as TableColumn<CrmOpportunity>['meta'] },
  { id: 'source', header: t('crm.opportunities.cols.source'), meta: { class: { th: 'text-start w-[140px]', td: 'whitespace-nowrap' } } as TableColumn<CrmOpportunity>['meta'] },
  { id: 'probability', header: t('crm.opportunities.cols.probability'), meta: { class: { th: 'text-start w-[110px]', td: 'whitespace-nowrap' } } as TableColumn<CrmOpportunity>['meta'] },
  { id: 'agent', header: t('crm.opportunities.cols.agent'), meta: { class: { th: 'text-start w-[160px]', td: 'whitespace-nowrap' } } as TableColumn<CrmOpportunity>['meta'] },
  { id: 'next_call', header: t('crm.opportunities.cols.nextCall'), meta: { class: { th: 'text-start w-[200px]', td: 'whitespace-nowrap' } } as TableColumn<CrmOpportunity>['meta'] },
])
const createLabel = computed(() => term('opportunity', 'one'))
const statusLabel = (item: CrmOpportunity) => t(`crm.opportunities.status.${item.status}`)
const statusTone = (item: CrmOpportunity) => (item.status === 'won' ? 'success' : 'destructive')
</script>

<template>
  <SharedForbiddenState v-if="!can('crm.leads.read')" />
  <SharedListCard v-else>
    <template #filters>
      <SharedFilterBar embedded class="w-full" :active-count="count" :default-open="count > 0" :disabled="!hydrated" @clear="clearFilters">
        <template #search>
          <form @submit.prevent="update({ q: search.trim() || undefined, page: undefined })"><UInput v-model="search" class="w-full" icon="i-lucide-search" :placeholder="t('crm.opportunities.list.search')" :aria-label="t('crm.opportunities.list.search')" :disabled="!hydrated" /></form>
        </template>
        <USelect variant="soft" class="w-full md:w-40" :model-value="String(filters.stage_id ?? ALL)" :items="stageItems" :aria-label="t('crm.opportunities.list.stage')" :disabled="!hydrated" @update:model-value="value => update({ stage_id: choice(value), page: undefined })" />
        <USelect variant="soft" class="w-full md:w-40" :model-value="String(filters.source_id ?? ALL)" :items="sourceItems" :aria-label="t('crm.opportunities.list.source')" :disabled="!hydrated" @update:model-value="value => update({ source_id: choice(value), page: undefined })" />
        <USelect variant="soft" class="w-full md:w-40" :model-value="filters.status ?? 'open'" :items="statusItems" :aria-label="t('crm.opportunities.list.statusFilter')" :disabled="!hydrated" data-testid="crm-filter-status" @update:model-value="value => update({ status: value === 'open' ? undefined : String(value), page: undefined })" />
        <SharedPersonPicker v-if="canAssign" v-model="agent" value-key="user_id" class="w-full md:w-44" :placeholder="t('crm.opportunities.list.agentPicker')" :aria-label="t('crm.opportunities.list.agent')" :disabled="!hydrated" />
        <USwitch v-model="due" :label="t('crm.opportunities.list.due')" :disabled="!hydrated" data-testid="crm-filter-due" />
        <template v-if="canAssign">
          <USwitch v-model="unassigned" :label="t('crm.opportunities.list.unassigned')" :disabled="!hydrated" />
          <USwitch v-model="needsManager" :label="t('crm.opportunities.list.needsManager')" :disabled="!hydrated" />
        </template>
      </SharedFilterBar>
    </template>
    <SharedPageState v-if="query.error.value" :error="query.error.value" @retry="query.refetch()" />
    <SharedEmptyState :icon="count ? 'i-lucide-filter-x' : 'i-lucide-handshake'" v-else-if="!query.isPending.value && !items.length" class="m-(--liwan-card-pad-dense)" :title="t(count ? 'app.noResults' : 'crm.opportunities.list.empty')" />
    <div v-else-if="board" class="min-w-0 p-(--liwan-card-pad-dense)">
      <CrmOpportunityBoard :loading="query.isPending.value || stages.isLoading.value" :stages="stages.data.value?.items ?? []" :items="items" :to="recordTo" :now="now" :create-to="createTo" :create-label="createLabel" :can-move="canMove" @move="mover.request" />
      <CrmOpportunityMoveSheet :move="mover.active.value" :stages="stages.data.value?.items ?? []" :packages="packages.data.value?.items ?? []" :lost-reasons="lostReasons.data.value?.items ?? []" :pending="mover.pending.value" :error="mover.error.value" :conflict="mover.conflict.value" @confirm="mover.confirm" @cancel="mover.cancel" />
    </div>
    <div v-else class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,760px)] [&_table]:table-fixed">
      <SharedDataTable bare :rows="items" :columns="columns" row-key="id" :row-to="recordTo" :loading="query.isPending.value" :caption="t('nav.crm')">
        <template #contact-cell="{ row }">
          <div class="min-w-0">
            <span class="flex min-w-0 items-center gap-2">
              <NuxtLink :to="recordTo(row.original)" class="min-w-0 truncate text-base font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" @click.stop>{{ row.original.contact_name }}</NuxtLink><SharedStatusBadge v-if="row.original.sales_hot" tone="warning" :label="t('crm.salesRequest.hot')" size="sm" />
              <SharedStatusBadge v-if="row.original.status !== 'pending'" :tone="statusTone(row.original)" :label="statusLabel(row.original)" size="sm" />
              <SharedStatusBadge v-else-if="row.original.needs_manager" tone="warning" :label="t('crm.opportunities.tag.needsManager')" size="sm" />
            </span>
            <div class="mt-0.5 flex min-w-0 items-center gap-1.5 text-xs text-muted">
              <SharedRecordNumber :value="row.original.id" />
            </div>
          </div>
        </template>
        <template #phone-cell="{ row }"><NuxtLink v-if="row.original.sales_hot" :to="recordTo(row.original)" class="text-sm font-medium text-primary hover:underline" @click.stop>{{ t('crm.salesRequest.openContact') }}</NuxtLink><a v-else-if="row.original.phone" :href="`tel:${row.original.phone}`" class="text-sm hover:underline" @click.stop><bdi dir="ltr" class="tabular-nums">{{ row.original.phone }}</bdi></a></template>
        <template #stage-cell="{ row }"><span class="text-sm">{{ row.original.stage?.name }}</span></template>
        <template #source-cell="{ row }"><CrmSourceChip v-if="row.original.source" :source="row.original.source" /><span v-else class="text-sm text-muted" aria-hidden="true">—</span></template>
        <template #probability-cell="{ row }"><span class="text-sm tabular-nums"><bdi dir="ltr">{{ row.original.probability }}%</bdi></span></template>
        <template #agent-cell="{ row }"><span class="text-sm" :class="{ 'text-muted': !row.original.user }">{{ row.original.user?.name ?? t('crm.opportunities.tag.pool') }}</span></template>
        <template #next_call-cell="{ row }">
          <span v-if="row.original.next_call_at" class="text-sm tabular-nums" :class="{ 'text-warning': isCallDue(row.original, now) }">
            <time :datetime="row.original.next_call_at" :title="formatDateTime(row.original.next_call_at, timeZone)">{{ relativeTime(row.original.next_call_at, now, locale) }}</time>
          </span>
          <span v-else class="text-sm text-muted" aria-hidden="true">—</span>
        </template>
        <template #mobile-row="{ row }">
          <div class="flex items-center gap-3">
            <NuxtLink :to="recordTo(row)" class="flex min-w-0 flex-1 flex-col gap-1">
              <span class="flex min-w-0 items-center gap-2"><span class="min-w-0 truncate font-semibold text-highlighted">{{ row.contact_name }}</span><SharedStatusBadge v-if="row.sales_hot" tone="warning" :label="t('crm.salesRequest.hot')" size="sm" /><SharedStatusBadge v-if="row.status !== 'pending'" :tone="statusTone(row)" :label="statusLabel(row)" size="sm" /></span>
              <span class="truncate text-sm text-muted"><bdi dir="ltr" class="tabular-nums">{{ row.phone }}</bdi></span>
              <span class="truncate text-sm text-muted tabular-nums">{{ row.stage?.name }} · {{ row.probability }}% · {{ row.user?.name ?? t('crm.opportunities.tag.pool') }}</span>
              <CrmSourceChip v-if="row.source" :source="row.source" class="self-start" />
              <time v-if="row.next_call_at" class="text-sm" :class="isCallDue(row, now) ? 'text-warning' : 'text-muted'" :datetime="row.next_call_at">{{ relativeTime(row.next_call_at, now, locale) }}</time>
            </NuxtLink>
            <UButton v-if="row.sales_hot" :to="recordTo(row)" color="neutral" variant="soft" square icon="i-lucide-contact" :aria-label="t('crm.salesRequest.openContact')" :title="t('crm.salesRequest.openContact')" @click.stop />
            <CrmCallButton v-else-if="row.phone" :phone="row.phone" :name="row.contact_name" />
          </div>
        </template>
      </SharedDataTable>
    </div>
    <template v-if="!query.error.value && items.length" #footer>
      <p v-if="board" class="text-xs text-muted">{{ total > items.length ? t('crm.opportunities.board.capped', { count: items.length }) : t('crm.opportunities.list.results', { shown: items.length, total }) }}</p>
      <SharedListFooter v-else :count-label="t('crm.opportunities.list.results', { shown: items.length, total })" :page="page" :pages="pages" :disabled="!hydrated || query.isFetching.value" @update:page="value => update({ page: String(value) })" />
    </template>
  </SharedListCard>
</template>
