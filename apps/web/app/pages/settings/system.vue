<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { StorageInventorySchema } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import MaintenanceSettings from '@/components/settings/MaintenanceSettings.vue'
import { useMaintenance, useMaintenanceActions } from '@/composables/useMaintenance'
import { useTenantExport } from '@/composables/useTenantExport'
import { exportStateTone, isBranchIdentity } from '@/utils/tenantExport'

// The system settings: storage, maintenance and data export, each a card hidden from a user who lacks its capability.
// The maintenance create panel opens over the settings page itself (owner decision 2026-11-27); every other route
// (storage, export, a booking's edit page) renders alone as a sub-page.
const route = useRoute()
const { t } = useI18n()
const { parts, shows } = useSettingsPage('system')
const { can } = useAccess()
const { me } = useMe()
const { $api } = useApi()
const canEditMaintenance = computed(() => can('settings.maintenance.manage') && !me.value?.read_only)
const normalizedPath = computed(() => route.path.replace(/\/+$/, '') || '/')
const isSubPage = computed(() => normalizedPath.value !== '/settings/system' && normalizedPath.value !== '/settings/system/maintenance/new')
const { data, isLoading, error, refetch } = useMaintenance(() => !isSubPage.value && shows('maintenance'))
const { preference, update } = useMaintenanceActions()
async function reloadSnapshot() {
  const { data: snapshot, error: failure } = await refetch()
  if (!snapshot) throw failure
  return snapshot
}

const storage = useQuery({
  queryKey: computed(() => ['settings', 'storage', 'summary', me.value?.id, me.value?.company?.id]),
  enabled: computed(() => !isSubPage.value && shows('storage') && !!me.value),
  queryFn: ({ signal }) => $api('/api/v1/settings/storage', {
    query: { limit: 1, offset: 0 },
    schema: StorageInventorySchema,
    signal,
  }),
})
const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 })
const mib = (value: number) => t('settings.storage.mib', { value: number.format(value) })
function formatBytes(value: number) {
  if (value >= 1024 ** 2) return mib(value / (1024 ** 2))
  if (value >= 1024) return t('settings.storage.kib', { value: number.format(value / 1024) })
  return t('settings.storage.bytes', { value: number.format(value) })
}
const storageSummary = computed(() => storage.data.value?.summary ?? null)
const storageCount = computed(() => storage.data.value?.total ?? 0)
const storageSystemOnly = computed(() => (storageSummary.value?.used_bytes ?? 0) > 0 && storageCount.value === 0)
const storageUsedPercent = computed(() => {
  const summary = storageSummary.value
  if (!summary || !summary.limit_mb || summary.limit_mb <= 0) return null
  return Math.min(100, Math.round((summary.used_bytes / (summary.limit_mb * 1024 * 1024)) * 100))
})
const storageTone = computed(() => {
  const summary = storageSummary.value
  if (summary && summary.over_limit_bytes > 0) return 'warning' as const
  return (storageUsedPercent.value ?? 0) >= 85 ? 'warning' as const : 'primary' as const
})

const { list: tenantExports } = useTenantExport(() => !isSubPage.value && shows('export') && !!me.value && !isBranchIdentity(me.value))
const latestExport = computed(() => tenantExports.data.value?.items?.[0] ?? null)
const exportTz = computed(() => me.value?.tz || 'Asia/Riyadh')
</script>

<template>
  <SharedSettingsPage v-if="!isSubPage">
    <SharedPageHeader :title="t('settings.sections.system.title')" :description="t(shows('export') ? 'settings.sections.system.description' : 'settings.sections.system.descriptionNoExport')" icon="i-lucide-server" />
    <SharedForbiddenState v-if="!parts.length" :description="t('settings.forbidden')" />
    <template v-else>
      <SharedRecordSection v-if="shows('storage')" id="storage" variant="panel" class="liwan-settings-anchor" :title="t('settings.storage.title')" :description="t('settings.storage.description')">
        <template #actions>
          <UButton to="/settings/system/storage" size="sm" color="neutral" variant="outline" data-testid="system-storage-open">{{ t('settings.storage.open') }}</UButton>
        </template>
        <SharedPageState :loading="storage.isLoading.value" :error="storage.error.value" @retry="storage.refetch()">
          <div v-if="storage.data.value" class="space-y-2.5" data-testid="system-storage-summary">
            <div class="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span v-if="storageSummary" class="font-medium text-highlighted">
                {{ storageSummary.limit_mb === null
                  ? t('settings.storage.summaryUsedUnlimited', { used: formatBytes(storageSummary.used_bytes) })
                  : t('settings.storage.summaryUsedOfLimit', { used: formatBytes(storageSummary.used_bytes), limit: mib(storageSummary.limit_mb) }) }}
              </span>
              <span v-if="!storageSystemOnly" class="text-muted" data-testid="system-storage-files-count">
                {{ storageCount > 0 ? t('settings.storage.summaryFiles', { count: storageCount }, storageCount) : t('settings.storage.summaryNoFiles') }}
              </span>
            </div>
            <p v-if="storageSystemOnly" class="text-xs text-muted" data-testid="system-storage-system-only">
              {{ t('settings.storage.systemDataOnly') }}
            </p>
            <SharedProgress v-if="storageUsedPercent !== null" size="sm" :value="storageUsedPercent" :tone="storageTone" :label="t('settings.storage.used')" />
          </div>
          <p v-else class="text-sm text-muted">{{ t('settings.storage.companyScope') }}</p>
        </SharedPageState>
      </SharedRecordSection>
      <SharedPageState v-if="shows('maintenance')" :loading="isLoading" :error="error" @retry="refetch()">
        <MaintenanceSettings v-if="data" :snapshot="data" :can-edit="canEditMaintenance" :reload="reloadSnapshot" :save-preference="value => preference.mutateAsync(value)" :update-booking="(id, value) => update.mutateAsync({ id, value })" />
      </SharedPageState>
      <SharedRecordSection v-if="shows('export')" id="export" variant="panel" class="liwan-settings-anchor" :title="t('settings.tenantExport.title')" :description="t('settings.tenantExport.description')">
        <template #actions>
          <UButton to="/settings/system/export" size="sm" color="neutral" variant="outline" data-testid="system-export-open">{{ t('settings.tenantExport.open') }}</UButton>
        </template>
        <SharedPageState :loading="tenantExports.isLoading.value" :error="tenantExports.error.value" @retry="tenantExports.refetch()">
          <div v-if="latestExport" class="flex flex-wrap items-center gap-2 text-sm" data-testid="system-export-summary">
            <SharedStatusBadge size="sm" :tone="exportStateTone(latestExport.state)" :label="t(`settings.tenantExport.states.${latestExport.state}`)" />
            <span class="text-muted">{{ t('settings.tenantExport.latestAt', { date: formatDateTime(latestExport.finished_at ?? latestExport.requested_at, exportTz) || t('settings.tenantExport.noDate') }) }}</span>
          </div>
          <p v-else class="text-sm text-muted" data-testid="system-export-empty">{{ t('settings.tenantExport.summaryEmpty') }}</p>
        </SharedPageState>
      </SharedRecordSection>
    </template>
  </SharedSettingsPage>
  <NuxtPage />
</template>
