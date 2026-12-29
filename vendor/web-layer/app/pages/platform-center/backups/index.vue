<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import { BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import { PLATFORM_READ_PAGE_SIZE, platformBackupStatusSchema } from '@liwan/commercial-contracts/platform/read'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import BackupEvidence from '../../../components/platform-center/backups/BackupEvidence.vue'
import { backupRows, type BackupRow } from '../../../components/platform-center/backups/backupView'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'

const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const page = computed(() => listPageNumber(singleQueryValue(route.query.page)))
const { data, error, status, refresh } = usePlatformCenterApi('/backups', platformBackupStatusSchema, {
  query: () => ({ page: page.value > 1 ? page.value : undefined }),
  lazy: true,
})
useLastPageClamp({ page: () => page.value, total: () => data.value?.total, pageSize: PLATFORM_READ_PAGE_SIZE })
const loading = computed(() => status.value === 'pending')
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / PLATFORM_READ_PAGE_SIZE)))
const checkedAt = computed(() => data.value?.checked_at ?? '')
const rows = computed<BackupRow[]>(() => data.value && !error.value ? backupRows(data.value, t('platformCenterBackups.control'), can('platform_center.workspaces.read')) : [])
const sections = ['scheduled', 'watch', 'manual', 'drill'] as const
const columns = computed<TableColumn<BackupRow>[]>(() => [
  { id: 'source', header: t('platformCenterBackups.source') },
  ...sections.map(id => ({ id, header: t(`platformCenterBackups.${id}`), meta: { class: { td: 'align-top whitespace-normal min-w-36' } } })),
])
function goToPage(next: number) {
  return router.replace({ path: route.path, query: next > 1 ? { page: String(next) } : {} })
}
</script>

<template>
  <SharedListPage :title="t('platformCenterBackups.title')">
    <template #actions>
      <UButton color="neutral" variant="outline" icon="i-lucide-refresh-cw" :loading="loading" :disabled="!hydrated" :label="t('platformCenterBackups.refresh')" @click="refresh()" />
    </template>
    <p v-if="data" class="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted">
      <span>{{ t('platformCenter.common.total', { total: data.total }) }}</span>
      <span>{{ t('platformCenterBackups.checkedAt') }} <bdi>{{ formatDateTime(checkedAt, BUSINESS_TIME_ZONE) }}</bdi></span>
    </p>
    <SharedDataTable
      :rows="rows" :columns="columns" row-key="id" :loading="loading" :error="error"
      :empty-text="t('platformCenterBackups.empty')" :caption="t('platformCenterBackups.title')"
      :page="page" :pages="pages" @retry="refresh()" @update:page="goToPage"
    >
      <template #source-cell="{ row: { original } }">
        <NuxtLink v-if="original.to" :to="original.to" class="font-medium text-primary hover:underline"><bdi>{{ original.label }}</bdi></NuxtLink>
        <span v-else class="font-medium">{{ original.label }}</span>
      </template>
      <template v-for="section in sections" :key="section" #[`${section}-cell`]="{ row: { original } }">
        <BackupEvidence :section="section" :row="original" :checked-at="checkedAt" />
      </template>
      <template #mobile-row="{ row }">
        <NuxtLink v-if="row.to" :to="row.to" class="font-medium text-primary hover:underline"><bdi>{{ row.label }}</bdi></NuxtLink>
        <span v-else class="font-medium">{{ row.label }}</span>
        <dl class="mt-2 space-y-2">
          <div v-for="section in sections" :key="section" class="space-y-1">
            <dt class="text-sm font-medium text-muted">{{ t(`platformCenterBackups.${section}`) }}</dt>
            <dd><BackupEvidence :section="section" :row="row" :checked-at="checkedAt" /></dd>
          </div>
        </dl>
      </template>
    </SharedDataTable>
  </SharedListPage>
</template>
