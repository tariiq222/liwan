<script setup lang="ts">
// The personal task list, shared by «أعمالي» (?view=tasks) and the /my-tasks page, which redirects here. It is the
// page that used to live at /my-tasks, moved whole: the list state, the debounced search, the KPI strip, the table and
// card views and the row navigation are unchanged.
import type { TableColumn } from '@nuxt/ui'
import type { RouteLocationNormalized } from 'vue-router'
import { refDebounced } from '@vueuse/core'
import FilterBar from '@liwan/ui/app/components/shared/data/FilterBar.vue'
import MyTaskRow from '@/components/personal-tasks/MyTaskRow.vue'
import type { MyTaskListPage } from '@liwan/contracts'
import { useMyTaskList } from '@/composables/useMyTaskList'
import { useMyTaskSummary } from '@/composables/useMyTaskSummary'
import { useCreateMyTask, useMyTaskTransition } from '@/composables/useMyTasks'
import { ApiError } from '@/composables/useApi'
import { myTaskKpiTiles } from '@/utils/myTaskKpi'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { errorStateKind } from '@liwan/ui/app/utils/errorState'
import type { LocationQueryRaw } from 'vue-router'
import { currentListView } from '@liwan/ui/app/utils/listView'

// The workspace tab («أعمالي») and this list's own table/cards choice are two different settings that both wanted the
// `view` key: switching to cards wrote `?view=cards`, which the workspace read as «neither tab», and the panel unmounted.
// The tab keeps `view` (DESIGN.md §3 records `?view=tasks`); this list's layout lives in `layout`.
const LAYOUT_KEY = 'layout'
function layoutQuery(query: LocationQueryRaw, value: string): LocationQueryRaw {
  return { ...query, [LAYOUT_KEY]: value === views.value[0]?.value ? undefined : value }
}
import { useRowNavigation } from '@liwan/ui/app/composables/useRowNavigation'
import {
  listPatch,
  MY_TASK_SCOPES,
  MY_TASK_SOURCES,
  MY_TASK_SORTS,
  MY_TASK_TABS,
  MY_TASK_PAGE_SIZE,
  parseListState,
  toListParams,
  type MyTaskListState,
} from '@/utils/myTaskList'
import { lastPageOffset } from '@/utils/routeQuery'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const toast = useToast()

// The URL is the single source of truth for tab, scope, source, sort and search.
const state = computed(() => parseListState(route.query))
const search = ref(state.value.q)
const debouncedSearch = refDebounced(search, 250)

const query = useMyTaskList(computed(() => toListParams(state.value)))
const lastPage = shallowRef<MyTaskListPage | null>(null)
watch(query.data, value => { if (value) lastPage.value = value }, { immediate: true })
const restricted = computed(() => ['forbidden', 'notFound'].includes(errorStateKind(query.error.value)))
const displayed = computed(() => restricted.value ? null : query.data.value ?? (query.error.value ? lastPage.value : null))
const rawItems = computed(() => displayed.value?.items ?? [])
const items = computed(() => state.value.source === 'all' ? rawItems.value : rawItems.value.filter(task => task.source === state.value.source))
const total = computed(() => state.value.source === 'all' ? (displayed.value?.total ?? 0) : items.value.length)
const page = computed(() => Math.floor(state.value.offset / MY_TASK_PAGE_SIZE) + 1)
const pages = computed(() => Math.ceil((displayed.value?.total ?? 0) / MY_TASK_PAGE_SIZE))

// The local date is unknown on the server and can differ from the browser's: it is read after mount (so
// hydration matches, with no overdue styling during SSR) and again when the tab becomes visible.
const today = ref<string | null>(null)
function refreshToday() { today.value = localIsoDay() }
onMounted(() => {
  refreshToday()
  document.addEventListener('visibilitychange', onVisible)
})
onBeforeUnmount(() => document.removeEventListener('visibilitychange', onVisible))
function onVisible() { if (document.visibilityState === 'visible') refreshToday() }

// A failed next page or background refetch must not hide the rows already loaded.
const inlineError = computed(() => items.value.length > 0 && !!query.error.value)
function retryInline() { void query.refetch() }

function update(patch: Partial<MyTaskListState>, nextView?: string) {
  if (!isCurrentList() || disposed) return
  const next = { q: search.value.trim(), ...patch }
  const write = ++lastWrite
  lastPushed = next.q
  writesInFlight++
  void router.replace({ query: listPatch(nextView ? layoutQuery(route.query, nextView) : route.query, next), hash: router.currentRoute.value.hash })
    .then(failure => { if (failure && write === lastWrite) lastPushed = null })
    .catch(() => { if (write === lastWrite) lastPushed = null })
    .finally(() => { writesInFlight--; flushSearch() })
}

// The last search this page wrote to the URL. Its navigation lands later than the keystrokes typed
// meanwhile, so a landing of that very value must not overwrite the input: only an external change
// (back/forward, a link) differs from both the input and `lastPushed` and is copied into the input.
let lastPushed: string | null = null
let pendingSearch: string | null = null
let pendingNavigation: RouteLocationNormalized | null = null
let writesInFlight = 0
let lastWrite = 0
let disposed = false
// The list's own page is wherever it is mounted («أعمالي» at /work since the pages merged). It is captured once at
// setup, not read live: `isCurrentList` asks whether the router has left this page, and a value that followed the
// route would always match itself.
const listPath = route.path.replace(/\/+$/, '') || '/'
function isCurrentList() { return (router.currentRoute.value.path.replace(/\/+$/, '') || '/') === listPath }
const stopNavigationStart = useNuxtApp().hook('liwan:navigation:start', to => { pendingNavigation = to })
function settleNavigation(to: RouteLocationNormalized) {
  if (to !== pendingNavigation) return
  pendingNavigation = null
  // Let the route watcher apply an external search before deciding whether a paused write remains.
  if (!writesInFlight) queueMicrotask(flushSearch)
}
const stopAfterEach = router.afterEach(to => settleNavigation(to))
const stopOnError = router.onError((_error, to) => settleNavigation(to))
onScopeDispose(() => { disposed = true; stopNavigationStart(); stopAfterEach(); stopOnError() })
// A past-the-end offset jumps to the last page. Immediate and after hydration, because a list that arrived with the
// server render never changes `data` or `isFetching` on the client, so a plain watcher would never see it.
watch([query.data, query.isFetching, hydrated], ([data, fetching, ready]) => {
  if (!data || fetching || !ready) return
  const last = lastPageOffset(data.total, MY_TASK_PAGE_SIZE)
  if (state.value.offset > last) update({ offset: last })
}, { immediate: true })
function flushSearch() {
  if (disposed || pendingNavigation || writesInFlight || !isCurrentList() || pendingSearch === null) return
  const next = pendingSearch
  pendingSearch = null
  if (next === state.value.q) return
  update({ q: next })
}
watch(() => state.value.q, value => {
  if (value === lastPushed) {
    lastPushed = null
    return
  }
  pendingSearch = null
  if (value !== search.value.trim()) search.value = value
})
watch(debouncedSearch, value => {
  const next = value.trim()
  pendingSearch = next
  flushSearch()
})

const tabItems = computed(() => MY_TASK_TABS.map(value => ({ value, label: t(`myTasks.list.tabs.${value}`) })))
const scopeItems = computed(() => MY_TASK_SCOPES.map(value => ({ value, label: t(`myTasks.list.filters.${value}`) })))
const sourceItems = computed(() => MY_TASK_SOURCES.map(value => ({ value, label: t(`myTasks.list.source.${value}`) })))
const sortItems = computed(() => MY_TASK_SORTS.map(value => ({ value, label: t(`myTasks.list.sort.${value}`) })))

const activeFilterCount = computed(() => Number(Boolean(state.value.q)) + Number(state.value.scope !== 'all') + Number(state.value.source !== 'all'))
const emptyText = computed(() => state.value.q ? t('myTasks.list.empty.search')
  : state.value.source !== 'all' ? t('myTasks.list.empty.source')
  : total.value > 0 ? t('myTasks.list.empty.page')
  : state.value.scope !== 'all' ? t('myTasks.list.empty.scope') : t(`myTasks.list.empty.${state.value.tab}`))

function clearFilters() {
  search.value = ''
  update({ q: '', scope: 'all', source: 'all' })
}
// The list URL as it will be once the debounced search lands: every row carries it as its `returnTo`.
const liveListPath = computed(() => router.resolve({ path: listPath, query: listPatch(route.query, { q: search.value.trim() }), hash: route.hash }).fullPath)
const rowTo = (task: (typeof items.value)[number]) => ({
  path: task.source === 'project' ? task.href : `/my-tasks/${task.id}`,
  query: { returnTo: liveListPath.value },
})
// The KPI strip follows the list's scope and search; its open tile returns to the open tab with those kept.
const { shown: kpisShown } = useKpiVisibility()
const summary = useMyTaskSummary(() => { const { q, scope } = toListParams(state.value); return { q, scope } }, kpisShown)
const openTo = computed(() => state.value.tab === 'open' ? undefined : router.resolve({ path: listPath, query: listPatch(route.query, { tab: 'open' }) }).href)
const kpiTiles = computed(() => summary.data.value ? myTaskKpiTiles(summary.data.value, t, openTo.value) : [])
const views = computed(() => [
  { value: 'table', label: t('myTasks.list.tableView'), icon: 'i-lucide-list', testId: 'my-tasks-view-table' },
  { value: 'cards', label: t('myTasks.list.cardView'), icon: 'i-lucide-layout-grid', testId: 'my-tasks-view-cards' },
])
const view = computed(() => currentListView(route.query[LAYOUT_KEY], views.value))
const cardList = ref<HTMLElement | null>(null)
useRowNavigation(cardList)
function setView(value: string) {
  if (value === view.value) return
  update({}, value)
}
const columns = computed<TableColumn<(typeof items.value)[number]>[]>(() => [
  { id: 'name', header: t('tasks.columns.title'), meta: { class: { th: 'min-w-64 w-[38%]', td: 'py-3' } } },
  { id: 'state', header: t('tasks.columns.state'), meta: { class: { th: 'w-32', td: 'py-3' } } },
  { id: 'deadline', header: t('tasks.columns.deadline'), meta: { class: { th: 'w-44', td: 'py-3' } } },
  { id: 'assignees', header: t('tasks.columns.assignees'), meta: { class: { th: 'w-40', td: 'py-3' } } },
])
const createTo = computed(() => can('tasks.tasks.create') ? { path: '/my-tasks/new', query: { returnTo: liveListPath.value } } : undefined)
const showEmptyAction = computed(() => !!(state.value.q || state.value.scope !== 'all' || state.value.source !== 'all' || (state.value.tab === 'open' && createTo.value)))
function openLiveTask(_event: MouseEvent, task: (typeof items.value)[number]) { void router.push(rowTo(task)).catch(() => undefined) }

// Inline quick-add and one-click completion toggle (DESIGN.md §3, 2026-11-21).
const { mutateAsync: createTask, isPending: quickCreating } = useCreateMyTask()
const { mutateAsync: transitionTask } = useMyTaskTransition()
const quickTitle = ref('')
const completingId = ref<number | null>(null)

async function submitQuickAdd() {
  const name = quickTitle.value.trim()
  if (!name || quickCreating.value) return
  try {
    await createTask({ name })
    quickTitle.value = ''
    toast.add({ title: t('myTasks.created'), color: 'success' })
  } catch (error) {
    toast.add({ title: error instanceof ApiError && error.message ? error.message : t('myTasks.errors.save'), color: 'error' })
  }
}

async function toggleComplete(task: (typeof items.value)[number]) {
  if (task.source !== 'personal' || completingId.value !== null) return
  const action = task.state === 'done' ? 'reopen' : 'done'
  completingId.value = task.id
  try {
    await transitionTask({ id: task.id, action })
    toast.add({ title: t(action === 'done' ? 'myTasks.completed' : 'myTasks.reopened'), color: 'success' })
  } catch (error) {
    toast.add({ title: error instanceof ApiError && error.message ? error.message : t('myTasks.errors.transition'), color: 'error' })
  } finally {
    completingId.value = null
  }
}
</script>

<template>
  <!-- Hosted directly inside «أعمالي» (work.vue owns the one SharedPageContainer and SharedPageHeader). -->
  <div class="space-y-(--liwan-gap-section)" data-testid="my-tasks-workspace">
    <UAlert v-if="inlineError" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('myTasks.list.loadError')">
      <template #actions>
        <UButton color="neutral" variant="outline" type="button" :disabled="!hydrated" @click="retryInline">{{ t('app.retry') }}</UButton>
      </template>
    </UAlert>
    <SharedKpiStrip v-if="hydrated" :tiles="kpiTiles" :loading="summary.isLoading.value" :label="t('myTasks.kpi.label')" data-testid="my-task-kpi-strip" />
    <SharedListCard>
      <template #filters>
        <div class="space-y-3">
          <div class="w-full min-w-0" data-testid="my-tasks-toolbar">
            <FilterBar class="w-full" embedded default-open :active-count="activeFilterCount" :disabled="!hydrated" @clear="clearFilters">
              <template #search>
                <UInput v-model="search" :disabled="!hydrated" type="search" :placeholder="t('myTasks.list.search')" :aria-label="t('myTasks.list.search')" icon="i-lucide-search" class="w-full" />
              </template>
              <SharedSegmentedControl :disabled="!hydrated" :label="t('myTasks.list.scope')" :items="scopeItems" :model-value="state.scope" @update:model-value="update({ scope: $event as MyTaskListState['scope'] })" />
              <USelect id="my-tasks-source" :model-value="state.source" :items="sourceItems" class="w-full md:w-36" :aria-label="t('myTasks.list.source.label')" :disabled="!hydrated" data-testid="my-tasks-source" @update:model-value="update({ source: $event as MyTaskListState['source'] })" />
              <USelect id="my-tasks-sort" :model-value="state.sort" :items="sortItems" class="w-full md:w-44" :aria-label="t('myTasks.list.sort.label')" :disabled="!hydrated" @update:model-value="update({ sort: $event as MyTaskListState['sort'] })" />
              <template #view>
                <SharedSegmentedControl :disabled="!hydrated" data-testid="my-tasks-tabs" :label="t('myTasks.title')" :items="tabItems" :model-value="state.tab" @update:model-value="update({ tab: $event as MyTaskListState['tab'] })" />
                <SharedViewSwitch :model-value="view" :options="views" @update:model-value="setView" />
              </template>
            </FilterBar>
          </div>
          <form v-if="can('tasks.tasks.create') && state.tab === 'open'" class="flex flex-wrap items-center gap-2 border-t border-default pt-3" data-testid="my-tasks-quick-add" @submit.prevent="submitQuickAdd">
            <UInput v-model="quickTitle" :disabled="!hydrated || quickCreating" icon="i-lucide-plus" :placeholder="t('myTasks.quickAdd.placeholder')" :aria-label="t('myTasks.quickAdd.placeholder')" class="min-w-52 flex-1" data-testid="my-tasks-quick-add-input" />
            <UButton type="submit" color="neutral" variant="outline" :loading="quickCreating" :disabled="!hydrated || quickCreating || !quickTitle.trim()" :label="t('myTasks.quickAdd.submit')" data-testid="my-tasks-quick-add-submit" />
          </form>
          <p v-if="state.tab !== 'open'" class="text-sm text-muted">{{ t(`myTasks.list.${state.tab}Hint`) }}</p>
        </div>
      </template>

      <SharedDataTable
        v-if="view === 'table'"
        bare
        :rows="items"
        :columns="columns"
        :row-key="task => `${task.source}:${task.id}`"
        :row-to="rowTo"
        :loading="query.isLoading.value"
        :error="items.length ? null : query.error.value"
        :empty-text="emptyText"
        :caption="t('myTasks.title')"
        @retry="query.refetch()"
      >
        <template v-if="showEmptyAction" #emptyAction>
          <UButton v-if="state.q || state.scope !== 'all' || state.source !== 'all'" type="button" color="neutral" variant="outline" :label="t('filterCard.clear')" :disabled="!hydrated" @click="clearFilters" />
          <UButton v-else :to="createTo" icon="i-lucide-plus" :label="t('myTasks.new')" />
        </template>
        <template #name-cell="{ row }"><MyTaskRow :task="row.original" :to="rowTo(row.original)" :today="today" part="name" :can-complete="can('tasks.tasks.write') && state.tab !== 'archived'" :completing="completingId === row.original.id" :hydrated="hydrated" @open="openLiveTask" @toggle-complete="toggleComplete" /></template>
        <template #state-cell="{ row }"><MyTaskRow :task="row.original" :to="rowTo(row.original)" :today="today" part="state" /></template>
        <template #deadline-cell="{ row }"><MyTaskRow :task="row.original" :to="rowTo(row.original)" :today="today" part="deadline" /></template>
        <template #assignees-cell="{ row }"><MyTaskRow :task="row.original" :to="rowTo(row.original)" :today="today" part="assignees" /></template>
      </SharedDataTable>
      <SharedPageState :empty-icon="state.q ? 'i-lucide-filter-x' : 'i-lucide-check-square'" v-else :loading="query.isLoading.value" :error="query.error.value" :keep-content="items.length > 0" :empty="!items.length" :empty-text="emptyText" @retry="query.refetch()">
        <template v-if="showEmptyAction" #emptyAction>
          <UButton v-if="state.q || state.scope !== 'all' || state.source !== 'all'" type="button" color="neutral" variant="outline" :label="t('filterCard.clear')" :disabled="!hydrated" @click="clearFilters" />
          <UButton v-else :to="createTo" icon="i-lucide-plus" :label="t('myTasks.new')" />
        </template>
        <ul ref="cardList" class="liwan-card-grid min-w-0 gap-(--liwan-gap-card) p-(--liwan-card-pad-dense)" :aria-label="t('myTasks.title')" data-testid="my-tasks-cards">
          <SharedSubCard v-for="(task, index) in items" :key="`${task.source}:${task.id}`" as="li" data-shortcut-row :data-row-index="index" tabindex="-1" class="outline-none focus-visible:ring-2 focus-visible:ring-primary">
            <MyTaskRow :task="task" :to="rowTo(task)" :today="today" part="card" :can-complete="can('tasks.tasks.write') && state.tab !== 'archived'" :completing="completingId === task.id" :hydrated="hydrated" @open="openLiveTask" @toggle-complete="toggleComplete" />
          </SharedSubCard>
        </ul>
      </SharedPageState>

      <template v-if="displayed" #footer>
        <SharedListFooter :count-label="t('myTasks.list.total', { count: total }, total)" count-test-id="my-tasks-total" :page="page" :pages="pages" :disabled="query.isFetching.value" @update:page="update({ offset: ($event - 1) * MY_TASK_PAGE_SIZE })" />
      </template>
    </SharedListCard>
  </div>
</template>
