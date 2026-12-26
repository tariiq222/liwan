<script setup lang="ts">
import { PLATFORM_READ_MAX_PAGE, PLATFORM_READ_PAGE_SIZE, platformWorkspaceBackupsSchema } from '@liwan/commercial-contracts/platform/read'
import { formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'
import { operationTo } from '../operations/operationView'
import { RESTORE_STATE_TONES } from './workspaces'

// The verified backups of one shared workspace and the restores started from them. Mounted only for a holder of the backups capability.
const props = defineProps<{ workspaceId: string }>()
const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const page = computed(() => Math.min(listPageNumber(route.query.backupPage), PLATFORM_READ_MAX_PAGE))
const { data, error, status, refresh } = usePlatformCenterApi(() => `/workspaces/${encodeURIComponent(props.workspaceId)}/backups`, platformWorkspaceBackupsSchema, { query: () => ({ page: page.value }) })
const items = computed(() => data.value?.items ?? [])
const pages = computed(() => Math.ceil((data.value?.total ?? 0) / PLATFORM_READ_PAGE_SIZE))
function setPage(next: number) {
  if (hydrated.value) void router.replace({ query: { ...route.query, backupPage: next > 1 ? String(next) : undefined } })
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('platformCenterWorkspaces.backups.title')" :description="t('platformCenterWorkspaces.backups.hint')" data-testid="workspace-backups">
    <SharedPageState :loading="(status === 'idle' || status === 'pending') && !data" :error="error" @retry="refresh">
      <template v-if="data">
        <UAlert v-if="!data.start.allowed" color="neutral" variant="subtle" icon="i-lucide-info" :title="t(`platformCenterWorkspaces.backups.refusal.${data.start.reason}`)">
          <template v-if="data.start.job_id" #actions>
            <UButton :to="operationTo({ id: data.start.job_id, source: 'shared' }, route.fullPath)" color="neutral" variant="outline" size="sm">{{ t('platformCenterWorkspaces.backups.viewBlocking') }}</UButton>
          </template>
        </UAlert>
        <p v-if="data.truncated" class="mt-3 text-sm text-muted">{{ t('platformCenterWorkspaces.backups.truncated') }}</p>
        <p v-if="!items.length" class="mt-3 text-sm text-muted">{{ t('platformCenterWorkspaces.backups.empty') }}</p>
        <ul v-else class="mt-3 divide-y divide-default">
          <li v-for="backup in items" :key="backup.backup_id" class="space-y-1 py-2.5 text-sm">
            <p class="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span class="font-medium text-highlighted">{{ formatLiwanDateTime(backup.created_at) }}</span>
              <bdi dir="ltr" class="break-all text-xs text-muted">{{ backup.backup_id }}</bdi>
              <span v-if="backup.started_by" class="text-muted">{{ t('platformCenterWorkspaces.backups.startedBy', { name: backup.started_by }) }}</span>
            </p>
            <p v-if="backup.approval" class="text-muted">
              {{ t('platformCenterWorkspaces.backups.approvalOpen', { time: formatLiwanDateTime(backup.approval.expires_at) }) }}
              <span v-if="backup.approval.approved_by">{{ t('platformCenterWorkspaces.backups.approvedBy', { name: backup.approval.approved_by }) }}</span>
            </p>
            <ul v-if="backup.restores.length" class="space-y-1">
              <li v-for="restore in backup.restores" :key="restore.job_id" class="flex flex-wrap items-center gap-2">
                <NuxtLink :to="operationTo({ id: restore.job_id, source: 'shared' }, route.fullPath)" class="text-highlighted hover:underline">{{ t('platformCenterWorkspaces.backups.restore', { time: formatLiwanDateTime(restore.created_at) }) }}</NuxtLink>
                <SharedStatusBadge :tone="RESTORE_STATE_TONES[restore.state]" :label="t(`platformCenterWorkspaces.backups.restoreState.${restore.state}`)" />
              </li>
            </ul>
          </li>
        </ul>
      </template>
    </SharedPageState>
    <SharedPagination class="mt-3" :page="page" :pages="pages" :disabled="status === 'pending'" @update:page="setPage" />
  </SharedRecordSection>
</template>
