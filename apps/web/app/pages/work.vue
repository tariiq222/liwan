<script setup lang="ts">
import { refDebounced } from '@vueuse/core'
import { filterWorkRows, groupByWork, parseWorkKind, sourcesOf, WORK_KINDS, WORK_ROWS_LIMIT, workCountLabel, type AttentionRowWithModule } from '@/composables/nav/attentionModel'
import { useAttention } from '@/composables/useAttention'
import { useCreateMyTask, useMyTaskTransition } from '@/composables/useMyTasks'
import { useModuleLabel } from '@/composables/useModuleLabel'
import { ApiError } from '@/composables/useApi'
import WorkRow from '@/components/work/WorkRow.vue'

// «أعمالي»: one personal workspace with two tabs (owner decision 2026-11-21). «بانتظاري» is the work the user's
// applications ask of them, split by what is asked (do, decide, follow), from the applications' own attention
// providers; its kind lives in `?tab=` and its filters (`source`, `q`) persist in the URL. «المهام» is the personal
// task list, which used to be /my-tasks; it lives in `?view=tasks` so the two query parameters never collide.
const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const { can } = useAccess()
const toast = useToast()
const sourceLabel = useModuleLabel()
const hydrated = useHydrated()
const { rows, pending, settled, failed, cappedKinds, refetch } = useAttention('all', { limit: WORK_ROWS_LIMIT })
const grouped = computed(() => groupByWork(rows.value))

// The workspace tab: «بانتظاري» (the default) or «المهام».
const workspaceTab = computed<'attention' | 'tasks'>(() => route.query.view === 'tasks' ? 'tasks' : 'attention')
const workspaceTabs = computed(() => [
  { value: 'attention', label: t('myTasks.work.tabs.attention') },
  { value: 'tasks', label: t('myTasks.work.tabs.tasks') },
])
async function selectWorkspaceTab(value: string) {
  if (value === workspaceTab.value) return
  // Strip stale query params belonging to the outgoing tab so switching tabs starts clean.
  await router.push({ path: '/work', query: value === 'tasks' ? { view: 'tasks' } : {} })
}

const kind = computed(() => parseWorkKind(route.query.tab))
const kindItems = computed(() => WORK_KINDS.map(value => ({
  value,
  label: `${t(`myTasks.work.kinds.${value}`)} (${workCountLabel(grouped.value[value].length, cappedKinds.value.includes(value))})`,
  testId: `work-tab-${value}`,
})))
async function selectKind(value: string) {
  const next = parseWorkKind(value)
  const { tab: _tab, ...rest } = route.query
  await router.push({ query: next === 'execute' ? rest : { ...rest, tab: next } })
}

const queryString = (val: unknown) => (typeof val === 'string' ? val : '')
const source = ref(workspaceTab.value === 'attention' ? (queryString(route.query.source) || 'all') : 'all')
const search = ref(workspaceTab.value === 'attention' ? queryString(route.query.q) : '')
const debouncedSearch = refDebounced(search, 250)

function replaceAttentionQuery(patch: { source?: string; q?: string }) {
  if (workspaceTab.value !== 'attention') return
  const next = { ...route.query }
  if ('source' in patch) {
    if (!patch.source || patch.source === 'all') delete next.source
    else next.source = patch.source
  }
  if ('q' in patch) {
    const trimmed = patch.q?.trim() ?? ''
    if (!trimmed) delete next.q
    else next.q = trimmed
  }
  void router.replace({ path: '/work', query: next })
}

watch(source, (value) => {
  if (workspaceTab.value !== 'attention') return
  const current = queryString(route.query.source) || 'all'
  if (value !== current) replaceAttentionQuery({ source: value })
})
watch(debouncedSearch, (value) => {
  if (workspaceTab.value !== 'attention') return
  const current = queryString(route.query.q)
  if (value.trim() !== current) replaceAttentionQuery({ q: value })
})
watch(() => [workspaceTab.value, route.query.source, route.query.q] as const, ([tab, qSource, qText]) => {
  if (tab !== 'attention') return
  const nextSource = queryString(qSource) || 'all'
  if (nextSource !== source.value) source.value = nextSource
  const nextText = queryString(qText)
  if (nextText !== search.value && nextText !== debouncedSearch.value.trim()) search.value = nextText
})

const sourceItems = computed(() => [
  { value: 'all', label: t('myTasks.work.allSources') },
  ...sourcesOf(rows.value).map(module => ({ value: module, label: sourceLabel(module) })),
])
// A source that no longer has rows (after all providers settle) falls back to all, so the list is never hidden by a stale filter.
watch([sourceItems, pending], ([items, isPending]) => { if (!isPending && !items.some(item => item.value === source.value)) source.value = 'all' })
const shown = computed(() => filterWorkRows(grouped.value[kind.value], { source: source.value, query: search.value }))
const activeFilters = computed(() => (source.value !== 'all' ? 1 : 0) + (search.value.trim() !== '' ? 1 : 0))
const filtering = computed(() => activeFilters.value > 0)
function clearFilters() {
  source.value = 'all'
  search.value = ''
  replaceAttentionQuery({ source: 'all', q: '' })
}

const createTo = computed(() => ({ path: '/my-tasks/new', query: { returnTo: route.fullPath } }))

// Inline personal task completion and quick-add (DESIGN.md §3, 2026-11-21).
const PERSONAL_TASK_PATH = /^\/my-tasks\/(\d+)$/
const { mutateAsync: createTask, isPending: quickCreating } = useCreateMyTask()
const { mutateAsync: transitionTask } = useMyTaskTransition()
const quickTitle = ref('')
const completingId = ref<number | null>(null)

function personalTaskId(row: AttentionRowWithModule): number | null {
  if (row.module !== 'tasks') return null
  const match = PERSONAL_TASK_PATH.exec(row.to)
  return match ? Number(match[1]) : null
}

async function completeWorkRow(row: AttentionRowWithModule) {
  const id = personalTaskId(row)
  if (!id || completingId.value !== null) return
  completingId.value = id
  try {
    await transitionTask({ id, action: 'done' })
    toast.add({ title: t('myTasks.completed'), color: 'success' })
  } catch (error) {
    toast.add({ title: error instanceof ApiError && error.message ? error.message : t('myTasks.errors.transition'), color: 'error' })
  } finally {
    completingId.value = null
  }
}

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
</script>

<template>
  <SharedPageContainer data-testid="work-page">
    <SharedPageHeader :title="t('myTasks.work.title')" :kpi-toggle="workspaceTab === 'tasks'">
      <UButton
        v-if="can('tasks.tasks.create')"
        :to="createTo"
        icon="i-lucide-plus"
        data-shortcut-create
        :label="t('myTasks.new')"
        :data-testid="workspaceTab === 'tasks' ? 'my-tasks-new' : 'work-new-task'"
      />
    </SharedPageHeader>
    <SharedSegmentedControl :disabled="!hydrated" :model-value="workspaceTab" :items="workspaceTabs" :label="t('myTasks.work.tabsLabel')" data-testid="workspace-tabs" class="self-start" @update:model-value="selectWorkspaceTab" />
    <!-- «المهام» is the personal task list itself, not a copy: the list keeps its own search, scope and view in the URL. -->
    <MyTasksWorkspace v-if="workspaceTab === 'tasks'" />
    <template v-else>
    <p class="-mt-2 text-sm text-muted">{{ t('myTasks.work.description') }}</p>
    <SharedListCard>
      <template #filters>
        <div class="min-w-0 space-y-3">
          <SharedSegmentedControl :disabled="!hydrated" :model-value="kind" :items="kindItems" :label="t('myTasks.work.kindsLabel')" data-testid="work-tabs" @update:model-value="selectKind" />
          <SharedFilterBar embedded :active-count="activeFilters" @clear="clearFilters">
            <template #search>
              <UInput v-model="search" :disabled="!hydrated" type="search" icon="i-lucide-search" :placeholder="t('myTasks.work.search')" :aria-label="t('myTasks.work.search')" data-testid="work-search" />
            </template>
            <USelect v-model="source" :disabled="!hydrated" :items="sourceItems" class="min-w-40" :aria-label="t('myTasks.work.source')" data-testid="work-source" />
          </SharedFilterBar>
          <form v-if="can('tasks.tasks.create')" class="flex flex-wrap items-center gap-2 border-t border-default pt-3" data-testid="work-quick-add" @submit.prevent="submitQuickAdd">
            <UInput v-model="quickTitle" :disabled="!hydrated || quickCreating" icon="i-lucide-plus" :placeholder="t('myTasks.quickAdd.placeholder')" :aria-label="t('myTasks.quickAdd.placeholder')" class="min-w-52 flex-1" data-testid="work-quick-add-input" />
            <UButton type="submit" color="neutral" variant="outline" :loading="quickCreating" :disabled="!hydrated || quickCreating || !quickTitle.trim()" :label="t('myTasks.quickAdd.submit')" data-testid="work-quick-add-submit" />
          </form>
        </div>
      </template>
      <SharedLoadingSkeleton v-if="!settled || (pending && !shown.length)" />
      <SharedErrorState v-else-if="failed" data-testid="work-error" @retry="refetch()" />
      <SharedEmptyState v-else-if="!shown.length" compact :title="filtering ? t('myTasks.work.noMatch') : t(`myTasks.work.empty.${kind}`)" data-testid="work-empty" />
      <template v-else>
        <ul class="divide-y divide-default" :aria-label="t(`myTasks.work.kinds.${kind}`)" data-testid="work-list">
          <WorkRow
            v-for="row in shown"
            :key="row.id"
            :row="row"
            :source-label="sourceLabel(row.module)"
            :can-complete="can('tasks.tasks.write') && personalTaskId(row) !== null"
            :completing="completingId === personalTaskId(row)"
            :hydrated="hydrated"
            @complete="completeWorkRow"
          />
        </ul>
        <div v-if="pending" class="flex items-center gap-2 border-t border-default px-(--liwan-card-pad-dense) py-2.5 text-xs text-muted" role="status" data-testid="work-loading-more">
          <SharedSaduLoader decorative class="[&_svg]:size-4" />
          <span>{{ t('app.loading') }}</span>
        </div>
      </template>
    </SharedListCard>
    </template>
  </SharedPageContainer>
</template>
