<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import { refDebounced } from '@vueuse/core'
import { BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import {
  PLATFORM_READ_PAGE_SIZE, platformOperationListSchema, platformWorkspaceListSchema, type PlatformOperation,
} from '@liwan/commercial-contracts/platform/read'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import {
  OPERATION_STATUS_FILTERS, OPERATIONS_PATH, operationFilters, operationStatusTone, operationTime, operationTo, workspaceTo,
} from '../../../components/platform-center/operations/operationView'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'
import { platformCenterUrl } from '../../../utils/platformCenter'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const filters = computed(() => operationFilters(route.query))
const page = computed(() => listPageNumber(singleQueryValue(route.query.page)))
const { data, error, status, refresh } = usePlatformCenterApi('/operations', platformOperationListSchema, {
  query: () => ({
    page: page.value > 1 ? page.value : undefined,
    workspace_id: filters.value.workspaceId,
    status: filters.value.status === 'all' ? undefined : filters.value.status,
  }),
  lazy: true,
})
useLastPageClamp({ page: () => page.value, total: () => data.value?.total, pageSize: PLATFORM_READ_PAGE_SIZE })
const loading = computed(() => status.value === 'pending')
const items = computed(() => data.value?.items ?? [])
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / PLATFORM_READ_PAGE_SIZE)))
function patch(change: Record<string, string | undefined>) {
  void router.replace({ path: route.path, query: { ...route.query, page: undefined, ...change } })
}

// The workspace filter asks the server by the typed text, once it is opened or typed into. The chosen workspace is named by
// the search results or, on a direct link, by the filtered rows themselves.
const requestFetch = useRequestFetch()
const workspaceSearch = ref('')
const workspaceQuery = refDebounced(workspaceSearch, 300)
const workspaceResults = ref<{ id: string; name: string }[]>([])
const workspacesFailed = ref(false)
let searchRound = 0
async function searchWorkspaces() {
  const round = ++searchRound
  try {
    const result = platformWorkspaceListSchema.parse(await requestFetch(platformCenterUrl('/workspaces', { q: workspaceQuery.value.trim().slice(0, 100) })))
    if (round !== searchRound) return
    workspaceResults.value = result.items
    workspacesFailed.value = false
  } catch {
    if (round === searchRound) workspacesFailed.value = true
  }
}
watch(workspaceQuery, () => { void searchWorkspaces() })
const workspaceName = (id: string) => workspaceResults.value.find(workspace => workspace.id === id)?.name
  ?? items.value.find(operation => operation.workspace_id === id)?.workspace_name ?? id
const workspaceItems = computed(() => [
  { value: 'all', label: t('platformCenterOperations.allWorkspaces') },
  ...(filters.value.workspaceId ? [{ value: filters.value.workspaceId, label: workspaceName(filters.value.workspaceId) }] : []),
  ...workspaceResults.value.filter(workspace => workspace.id !== filters.value.workspaceId).map(workspace => ({ value: workspace.id, label: workspace.name })),
])

const statusLabel = (value: string) => t(`platformCenterOperations.status.${value}`)
const statusItems = computed(() => OPERATION_STATUS_FILTERS.map(value => ({ value, label: statusLabel(value) })))
const filtered = computed(() => Boolean(filters.value.workspaceId) || filters.value.status !== 'all')
const typeLabel = (type: string) => t(`platformCenterOperations.types.${type}`, type)
const stageLabel = (stage: string) => t(`platformCenterOperations.stages.${stage}`, stage)
function timeText(operation: PlatformOperation) {
  const { kind, at } = operationTime(operation)
  return `${t(`platformCenterOperations.${kind}`)}: ${formatDateTime(at, BUSINESS_TIME_ZONE)}`
}
const rowTo = (operation: PlatformOperation) => operationTo(operation, route.fullPath)

const columns = computed<TableColumn<PlatformOperation>[]>(() => [
  { id: 'type', header: t('platformCenterOperations.type'), meta: { class: { th: 'min-w-44', td: 'max-w-0' } } },
  { id: 'status', header: t('platformCenterOperations.statusLabel'), meta: { class: { th: 'w-36', td: 'w-36 whitespace-nowrap' } } },
  { id: 'stage', header: t('platformCenterOperations.stage'), meta: { class: { th: 'w-36', td: 'w-36 whitespace-nowrap' } } },
  { id: 'workspace', header: t('platformCenterOperations.workspace'), meta: { class: { th: 'w-44', td: 'w-44 max-w-0' } } },
  { id: 'time', header: t('platformCenterOperations.time'), meta: { class: { th: 'w-52', td: 'w-52 whitespace-nowrap' } } },
])
</script>

<template>
  <SharedListPage :title="t('platformCenterOperations.title')">
    <template #actions>
      <UButton color="neutral" variant="outline" icon="i-lucide-refresh-cw" :loading="loading" :disabled="!hydrated" :label="t('platformCenterOperations.refresh')" @click="refresh()" />
    </template>
    <template #filters>
      <SharedFilterBar :active-count="Number(Boolean(filters.workspaceId)) + Number(filters.status !== 'all')" @clear="router.replace(OPERATIONS_PATH)">
        <SharedFilterField :label="t('platformCenterOperations.workspace')" for="platform-operations-workspace">
          <USelectMenu
            id="platform-operations-workspace"
            v-model:search-term="workspaceSearch"
            :model-value="filters.workspaceId || 'all'"
            :items="workspaceItems"
            value-key="value"
            :ignore-filter="true"
            :search-input="{ placeholder: t('platformCenterOperations.workspaceSearch') }"
            class="w-full"
            :disabled="!hydrated"
            @update:open="(open: boolean) => { if (open) void searchWorkspaces() }"
            @update:model-value="(value: string) => patch({ workspace_id: value === 'all' ? undefined : value })"
          />
          <UAlert v-if="workspacesFailed" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('platformCenterOperations.workspacesFailed')" :actions="[{ label: t('platformCenter.common.retry'), onClick: () => searchWorkspaces() }]" />
        </SharedFilterField>
        <SharedFilterChoice :label="t('platformCenterOperations.statusLabel')" :model-value="filters.status" :items="statusItems" :disabled="!hydrated" @update:model-value="value => patch({ status: value === 'all' ? undefined : String(value) })" />
        <template #active>
          <SharedFilterChip v-if="filters.workspaceId" :label="workspaceName(filters.workspaceId)" @remove="patch({ workspace_id: undefined })" />
          <SharedFilterChip v-if="filters.status !== 'all'" :label="statusLabel(filters.status)" @remove="patch({ status: undefined })" />
        </template>
      </SharedFilterBar>
    </template>
    <p v-if="data" class="text-sm text-muted">{{ t('platformCenter.common.total', { total: data.total }) }}</p>
    <SharedDataTable
      :rows="items" :columns="columns" row-key="id" :row-to="rowTo" :loading="loading" :error="error"
      :empty-text="t(filtered ? 'platformCenterOperations.noResults' : 'platformCenterOperations.empty')" :caption="t('platformCenterOperations.title')"
      :page="page" :pages="pages" @retry="refresh()" @update:page="value => patch({ page: value > 1 ? String(value) : undefined })"
    >
      <template #type-cell="{ row: { original } }"><NuxtLink :to="rowTo(original)" class="block min-w-0 truncate font-medium hover:underline">{{ typeLabel(original.type) }}</NuxtLink></template>
      <template #status-cell="{ row: { original } }"><SharedStatusBadge :tone="operationStatusTone(original.status)" :label="statusLabel(original.status)" /></template>
      <template #stage-cell="{ row: { original } }">{{ stageLabel(original.stage) }}</template>
      <template #workspace-cell="{ row: { original } }"><NuxtLink :to="workspaceTo(original.workspace_id)" class="block min-w-0 truncate text-primary hover:underline"><bdi>{{ original.workspace_name ?? original.workspace_id }}</bdi></NuxtLink></template>
      <template #time-cell="{ row: { original } }">{{ timeText(original) }}</template>
      <template #mobile-row="{ row }">
        <div class="flex flex-wrap justify-between gap-2">
          <NuxtLink :to="rowTo(row)" class="font-medium">{{ typeLabel(row.type) }}</NuxtLink>
          <SharedStatusBadge :tone="operationStatusTone(row.status)" :label="statusLabel(row.status)" />
        </div>
        <p class="mt-1 text-sm text-muted">
          {{ t('platformCenterOperations.stage') }}: {{ stageLabel(row.stage) }} · {{ t('platformCenterOperations.workspace') }}:
          <NuxtLink :to="workspaceTo(row.workspace_id)" class="text-primary hover:underline"><bdi>{{ row.workspace_name ?? row.workspace_id }}</bdi></NuxtLink>
        </p>
        <p class="mt-1 text-xs text-muted">{{ timeText(row) }}</p>
      </template>
    </SharedDataTable>
  </SharedListPage>
</template>
