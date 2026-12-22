<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import { BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import { PLATFORM_READ_PAGE_SIZE, platformCatalogListSchema, type PlatformCatalogVersion } from '@liwan/commercial-contracts/platform/read'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'
import { CATALOG_STATUS_TONE, sellableTierNames } from './releaseViews'

const props = defineProps<{ page: number }>()
const emit = defineEmits<{ 'update:page': [page: number] }>()
const { t } = useI18n()
const { data, error, status, refresh } = usePlatformCenterApi('/releases/catalog', platformCatalogListSchema, {
  query: () => ({ page: props.page > 1 ? props.page : undefined }),
  lazy: true,
})
useLastPageClamp({ page: () => props.page, total: () => data.value?.total, pageSize: PLATFORM_READ_PAGE_SIZE })
const items = computed(() => data.value?.items ?? [])
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / PLATFORM_READ_PAGE_SIZE)))
const day = (value: string) => formatDate(value, BUSINESS_TIME_ZONE)
const columns = computed<TableColumn<PlatformCatalogVersion>[]>(() => [
  { id: 'version', header: t('platformCenterReleases.catalog.version'), meta: { class: { th: 'min-w-36', td: 'min-w-36 whitespace-normal' } } },
  { id: 'status', header: t('platformCenterReleases.catalog.status'), meta: { class: { th: 'w-28', td: 'w-28 whitespace-nowrap' } } },
  { id: 'tiers', header: t('platformCenterReleases.catalog.sellableApps'), meta: { class: { th: 'min-w-0', td: 'min-w-0 whitespace-normal' } } },
  { id: 'modules', header: t('platformCenterReleases.catalog.baseModules'), meta: { class: { th: 'w-32', td: 'w-32' } } },
  { id: 'published', header: t('platformCenterReleases.catalog.published'), meta: { class: { th: 'w-40', td: 'w-40 whitespace-normal' } } },
  { id: 'imported', header: t('platformCenterReleases.catalog.imported'), meta: { class: { th: 'w-40', td: 'w-40 whitespace-normal' } } },
])
</script>

<template>
  <SharedRecordSection :title="t('platformCenterReleases.catalog.title')">
    <SharedDataTable
      :rows="items"
      :columns="columns"
      row-key="id"
      :loading="status === 'pending'"
      :error="error"
      :empty-text="t('platformCenterReleases.catalog.empty')"
      :caption="t('platformCenterReleases.catalog.title')"
      :page="props.page"
      :pages="pages"
      @update:page="value => emit('update:page', value)"
      @retry="refresh"
    >
      <template #version-cell="{ row: { original: version } }"><bdi dir="ltr" class="font-medium tabular-nums">{{ version.version }}</bdi></template>
      <template #status-cell="{ row: { original: version } }"><SharedStatusBadge :tone="CATALOG_STATUS_TONE[version.status]" :label="t(`platformCenterReleases.catalog.statuses.${version.status}`)" /></template>
      <template #tiers-cell="{ row: { original: version } }">{{ sellableTierNames(version).join('، ') || t('platformCenterReleases.catalog.none') }}</template>
      <template #modules-cell="{ row: { original: version } }"><span class="tabular-nums">{{ version.solution.base_modules.length }}</span></template>
      <template #published-cell="{ row: { original: version } }">
        <template v-if="version.published_at">
          <span class="whitespace-nowrap">{{ day(version.published_at) }}</span>
          <bdi v-if="version.published_by" class="block text-sm text-muted">{{ version.published_by }}</bdi>
        </template>
        <span v-else class="text-muted">{{ t('platformCenterReleases.catalog.none') }}</span>
      </template>
      <template #imported-cell="{ row: { original: version } }">
        <span class="whitespace-nowrap">{{ day(version.created_at) }}</span>
        <bdi v-if="version.imported_by" class="block text-sm text-muted">{{ version.imported_by }}</bdi>
      </template>
      <template #mobile-row="{ row: version }">
        <div class="flex flex-wrap items-start justify-between gap-2">
          <h3 class="font-medium"><bdi dir="ltr">{{ version.version }}</bdi></h3>
          <SharedStatusBadge :tone="CATALOG_STATUS_TONE[version.status]" :label="t(`platformCenterReleases.catalog.statuses.${version.status}`)" />
        </div>
        <p class="mt-2 text-sm">{{ t('platformCenterReleases.catalog.sellableApps') }}: {{ sellableTierNames(version).join('، ') || t('platformCenterReleases.catalog.none') }}</p>
        <p class="mt-1 text-sm text-muted">{{ t('platformCenterReleases.catalog.baseModules') }}: <span class="tabular-nums">{{ version.solution.base_modules.length }}</span></p>
        <p v-if="version.published_at" class="text-sm text-muted">{{ t('platformCenterReleases.catalog.published') }}: {{ day(version.published_at) }}<template v-if="version.published_by"> · <bdi>{{ version.published_by }}</bdi></template></p>
        <p class="text-sm text-muted">{{ t('platformCenterReleases.catalog.imported') }}: {{ day(version.created_at) }}<template v-if="version.imported_by"> · <bdi>{{ version.imported_by }}</bdi></template></p>
      </template>
    </SharedDataTable>
  </SharedRecordSection>
</template>
