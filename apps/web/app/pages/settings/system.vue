<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { StorageInventorySchema } from '@liwan/contracts'
import type { IconTint } from '@liwan/ui/app/types/shell'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import MaintenanceSettings from '@/components/settings/MaintenanceSettings.vue'
import { useMaintenance, useMaintenanceActions } from '@/composables/useMaintenance'
import { useTenantExport } from '@/composables/useTenantExport'
import { canReach } from '@/utils/accessPolicy'
import { exportStateTone, isBranchIdentity } from '@/utils/tenantExport'

// The system & data domain: three calm tabs (Storage & Export, Audit Logs, Settings/Maintenance).
// The maintenance create panel opens over the settings page itself (owner decision 2026-11-27); every other route
// (storage, export, a booking's edit page) renders alone as a sub-page.
type SystemTabId = 'storage' | 'audit' | 'settings'
interface SystemAuditRow {
  id: string
  titleKey: string
  summaryKey: string
  icon: string
  tint: IconTint
  to: string
  testId: string
}

const route = useRoute()
const hydrated = useHydrated()
const { t } = useI18n()
const { shows } = useSettingsPage('system')
const { title, description, icon, buildTabs } = useSettingsDomain('system')
const { can } = useAccess()
const { me } = useMe()
const { $api } = useApi()
const canReadMaintenance = computed(() => shows('maintenance') && me.value?.is_root_company === true)
const canEditMaintenance = computed(() => canReadMaintenance.value && can('settings.maintenance.manage') && me.value?.read_only === false)
const normalizedPath = computed(() => route.path.replace(/\/+$/, '') || '/')
const isSubPage = computed(() => normalizedPath.value !== '/settings/system' && normalizedPath.value !== '/settings/system/maintenance/new')
const { data, isLoading, error, refetch } = useMaintenance(() => !isSubPage.value && canReadMaintenance.value)
const { preference, update } = useMaintenanceActions()
async function reloadSnapshot() {
  const { data: snapshot, error: failure } = await refetch()
  if (!snapshot) throw failure
  return snapshot
}

const hasStorageTab = computed(() => shows('storage') || shows('export'))
const auditRows = computed<SystemAuditRow[]>(() => {
  if (!shows('audit')) return []
  const rows: SystemAuditRow[] = []
  if (can('access.audit.read')) {
    rows.push({
      id: 'access-log',
      titleKey: 'settings.domains.system.auditRows.accessLog.title',
      summaryKey: 'settings.domains.system.auditRows.accessLog.summary',
      icon: 'i-lucide-shield-check',
      tint: 'indigo',
      to: '/settings/team/access-log',
      testId: 'system-audit-access-log',
    })
  }
  if (canReach(me.value, 'finance.audit.read', '/settings/apps/finance/audit')) {
    rows.push({
      id: 'finance-audit',
      titleKey: 'settings.domains.system.auditRows.financeAudit.title',
      summaryKey: 'settings.domains.system.auditRows.financeAudit.summary',
      icon: 'i-lucide-landmark',
      tint: 'emerald',
      to: '/settings/apps/finance/audit',
      testId: 'system-audit-finance',
    })
  }
  if (canReach(me.value, 'hr.payroll.audit.read', '/settings/apps/hr/audit')) {
    rows.push({
      id: 'hr-audit',
      titleKey: 'settings.domains.system.auditRows.hrAudit.title',
      summaryKey: 'settings.domains.system.auditRows.hrAudit.summary',
      icon: 'i-lucide-id-card',
      tint: 'coral',
      to: '/settings/apps/hr/audit',
      testId: 'system-audit-hr',
    })
  }
  return rows
})
const hasAuditTab = computed(() => shows('audit') && auditRows.value.length > 0)
const hasSettingsTab = canReadMaintenance
const hasAnySystemTab = computed(() => hasStorageTab.value || hasAuditTab.value || hasSettingsTab.value)

const visibleTabIds = computed<SystemTabId[]>(() => [
  ...(hasStorageTab.value ? (['storage'] as const) : []),
  ...(hasAuditTab.value ? (['audit'] as const) : []),
  ...(hasSettingsTab.value ? (['settings'] as const) : []),
])
const hashPart = computed(() => (hydrated.value ? (route.hash ?? '').replace(/^#/, '') : ''))
const activeTab = computed<SystemTabId | null>(() => {
  if (hashPart.value === 'maintenance' && hasSettingsTab.value) return 'settings'
  if ((hashPart.value === 'storage' || hashPart.value === 'export') && hasStorageTab.value) return 'storage'
  if (hashPart.value === 'audit' && hasAuditTab.value) return 'audit'
  const wanted = typeof route.query?.tab === 'string' ? (route.query.tab as SystemTabId) : null
  if (wanted && visibleTabIds.value.includes(wanted)) return wanted
  return visibleTabIds.value[0] ?? null
})
const systemTabItems = computed(() => buildTabs([
  {
    id: 'storage',
    labelKey: 'settings.domains.system.tabs.storage',
    to: { query: { ...route.query, tab: 'storage' }, hash: '' },
    visible: hasStorageTab.value,
    active: activeTab.value === 'storage',
  },
  {
    id: 'audit',
    labelKey: 'settings.domains.system.tabs.audit',
    to: { query: { ...route.query, tab: 'audit' }, hash: '' },
    visible: hasAuditTab.value,
    active: activeTab.value === 'audit',
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.system.tabs.settings',
    to: { query: { ...route.query, tab: 'settings' }, hash: '' },
    visible: hasSettingsTab.value,
    active: activeTab.value === 'settings',
  },
]))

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
    <SharedPageHeader :title="title" :description="description" :icon="icon" />
    <SharedForbiddenState v-if="!hasAnySystemTab" :description="t('settings.forbidden')" />
    <template v-else>
      <SharedRouteTabs v-if="systemTabItems.length" :items="systemTabItems" :ariaLabel="t('settings.domains.system.title')" />

      <div v-if="hasStorageTab" v-show="activeTab === 'storage'" class="grid gap-(--liwan-gap-section)" data-testid="system-tab-storage">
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
      </div>

      <div v-if="hasAuditTab" v-show="activeTab === 'audit'" class="grid gap-(--liwan-gap-section)" data-testid="system-tab-audit">
        <SharedSettingsNavList
          id="audit"
          :title="t('settings.domains.common.auditSectionTitle')"
          :description="t('settings.domains.common.auditSectionDescription')"
          test-id="system-audit-list"
        >
          <SharedSettingsNavRow
            v-for="row in auditRows"
            :key="row.id"
            :label="t(row.titleKey)"
            :summary="t(row.summaryKey)"
            :icon="row.icon"
            :tint="row.tint"
            :to="row.to"
            :test-id="row.testId"
          />
        </SharedSettingsNavList>
      </div>

      <div v-if="hasSettingsTab" v-show="activeTab === 'settings'" class="grid gap-(--liwan-gap-section)" data-testid="system-tab-settings">
        <span v-if="!data" id="maintenance" class="liwan-settings-anchor block h-0" />
        <SharedPageState :loading="isLoading" :error="error" @retry="refetch()">
          <MaintenanceSettings v-if="data" :snapshot="data" :can-edit="canEditMaintenance" :reload="reloadSnapshot" :save-preference="value => preference.mutateAsync(value)" :update-booking="(id, value) => update.mutateAsync({ id, value })" />
        </SharedPageState>
      </div>
    </template>
  </SharedSettingsPage>
  <NuxtPage />
</template>
