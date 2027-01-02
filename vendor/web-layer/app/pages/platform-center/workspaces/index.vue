<script setup lang="ts">
import { PLATFORM_READ_MAX_PAGE, PLATFORM_READ_PAGE_SIZE, platformWorkspaceListSchema, type PlatformWorkspace } from '@liwan/commercial-contracts/platform/read'
import { formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import type { TableColumn } from '@nuxt/ui'
import WorkspaceDemos from '../../../components/platform-center/workspaces/WorkspaceDemos.vue'
import { WORKSPACES_PATH, WORKSPACE_STATUS_TONES, workspaceMode, workspacePath } from '../../../components/platform-center/workspaces/workspaces'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'

const { t } = useI18n()
const route = useRoute()
const { hydrated, filterQuery, page, search, committedSearch, update } = useRouteListFilters({ fallbackPath: () => WORKSPACES_PATH, safeReturnTo: value => safeListReturnTo(WORKSPACES_PATH, value) })
const mode = computed(() => workspaceMode(filterQuery.value.mode))
const { data, error, status, refresh } = usePlatformCenterApi('/workspaces', platformWorkspaceListSchema, {
  query: () => ({ page: Math.min(page.value, PLATFORM_READ_MAX_PAGE), q: committedSearch.value.trim().slice(0, 100), mode: mode.value }),
})
useLastPageClamp({ page: () => page.value, total: () => data.value?.total, pageSize: PLATFORM_READ_PAGE_SIZE })
const items = computed(() => data.value?.items ?? [])
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / PLATFORM_READ_PAGE_SIZE)))
const activeCount = computed(() => Number(Boolean(committedSearch.value)) + Number(Boolean(mode.value)))

const allModes = '__all__'
const modeOptions = computed(() => [
  { value: allModes, label: t('platformCenterWorkspaces.allModes') },
  ...(['saas', 'non_saas'] as const).map(value => ({ value, label: t(`platformCenterWorkspaces.mode.${value}`) })),
])
function setMode(value: unknown) { void update({ mode: workspaceMode(value), page: undefined }) }
function clearFilters() { search.value = ''; void update({ q: undefined, mode: undefined, page: undefined }) }
function setPage(next: number) { void update({ page: next > 1 ? String(next) : undefined }) }

const rowTo = (row: PlatformWorkspace) => ({ path: workspacePath(row.id), query: { returnTo: route.fullPath } })
const catalogText = (row: PlatformWorkspace) => [row.catalog_version, row.catalog_tier].filter(Boolean).join(' · ') || t('platformCenterWorkspaces.none')
const healthText = (row: PlatformWorkspace) => row.health_checked_at ? formatLiwanDateTime(row.health_checked_at) : t('platformCenterWorkspaces.none')
// `title` is SharedDataTable's own flag, which TanStack's ColumnMeta does not declare.
const titleMeta = { title: true, class: { th: 'text-start' } }
const columns = computed<TableColumn<PlatformWorkspace>[]>(() => [
  { accessorKey: 'name', header: t('platformCenterWorkspaces.columns.name'), meta: titleMeta },
  { accessorKey: 'status', header: t('platformCenterWorkspaces.columns.status') },
  { accessorKey: 'commercial_mode', header: t('platformCenterWorkspaces.columns.mode') },
  { accessorKey: 'hosting_model', header: t('platformCenterWorkspaces.columns.hosting') },
  { id: 'catalog', header: t('platformCenterWorkspaces.columns.catalog') },
  { accessorKey: 'health_checked_at', header: t('platformCenterWorkspaces.columns.healthChecked') },
])
</script>

<template>
  <SharedListPage :title="t('platformCenter.nav.workspaces')">
    <SharedListCard>
      <template #filters>
        <SharedFilterBar embedded :active-count="activeCount" :disabled="!hydrated" @clear="clearFilters">
          <template #search>
            <UInput v-model="search" icon="i-lucide-search" :maxlength="100" :placeholder="t('platformCenterWorkspaces.search')" :aria-label="t('platformCenterWorkspaces.search')" :disabled="!hydrated" />
          </template>
          <USelect class="w-full md:w-48" :items="modeOptions" :model-value="mode ?? allModes" :aria-label="t('platformCenterWorkspaces.columns.mode')" :disabled="!hydrated" @update:model-value="setMode" />
        </SharedFilterBar>
      </template>
      <SharedDataTable
        bare
        :rows="items" :columns="columns" row-key="id" :row-to="rowTo" :loading="status === 'idle' || status === 'pending'" :error="error"
        :empty-text="t('platformCenterWorkspaces.empty')" :caption="t('platformCenter.nav.workspaces')" @retry="refresh"
      >
        <template #status-cell="{ row }"><SharedStatusBadge :tone="WORKSPACE_STATUS_TONES[row.original.status]" :label="t(`platformCenterWorkspaces.status.${row.original.status}`)" /></template>
        <template #commercial_mode-cell="{ row }">{{ t(`platformCenterWorkspaces.mode.${row.original.commercial_mode}`) }}</template>
        <template #hosting_model-cell="{ row }">{{ t(`platformCenterWorkspaces.hosting.${row.original.hosting_model}`) }}</template>
        <template #catalog-cell="{ row }"><bdi>{{ catalogText(row.original) }}</bdi></template>
        <template #health_checked_at-cell="{ row }">{{ healthText(row.original) }}</template>
        <template #mobile-row="{ row }">
          <div class="flex items-start justify-between gap-3">
            <NuxtLink :to="rowTo(row)" class="min-w-0 truncate text-base font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary">{{ row.name }}</NuxtLink>
            <SharedStatusBadge :tone="WORKSPACE_STATUS_TONES[row.status]" :label="t(`platformCenterWorkspaces.status.${row.status}`)" />
          </div>
          <dl class="mt-3 grid grid-cols-2 gap-2 text-xs text-muted">
            <div><dt>{{ t('platformCenterWorkspaces.columns.mode') }}</dt><dd>{{ t(`platformCenterWorkspaces.mode.${row.commercial_mode}`) }}</dd></div>
            <div><dt>{{ t('platformCenterWorkspaces.columns.hosting') }}</dt><dd>{{ t(`platformCenterWorkspaces.hosting.${row.hosting_model}`) }}</dd></div>
            <div><dt>{{ t('platformCenterWorkspaces.columns.catalog') }}</dt><dd><bdi>{{ catalogText(row) }}</bdi></dd></div>
            <div><dt>{{ t('platformCenterWorkspaces.columns.healthChecked') }}</dt><dd>{{ healthText(row) }}</dd></div>
          </dl>
        </template>
      </SharedDataTable>
      <template v-if="data && items.length" #footer>
        <SharedListFooter :count-label="t('platformCenter.common.total', { total: data.total })" :page="page" :pages="pages" :disabled="status === 'pending'" @update:page="setPage" />
      </template>
    </SharedListCard>
    <WorkspaceDemos />
  </SharedListPage>
</template>
