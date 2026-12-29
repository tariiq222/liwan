<script setup lang="ts">
import { platformWorkspaceStateSchema } from '@liwan/commercial-contracts/platform/read'
import { formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import WorkspaceBackups from '../../../components/platform-center/workspaces/WorkspaceBackups.vue'
import WorkspaceOperations from '../../../components/platform-center/workspaces/WorkspaceOperations.vue'
import WorkspacePolicy from '../../../components/platform-center/workspaces/WorkspacePolicy.vue'
import WorkspaceWithdraw from '../../../components/platform-center/workspaces/WorkspaceWithdraw.vue'
import SupportVisitAction from '../../../components/platform-center/support/SupportVisitAction.vue'
import { customerAuditTo } from '../../../components/platform-center/audit/auditView'
import { operationTo } from '../../../components/platform-center/operations/operationView'
import { WORKSPACES_PATH, WORKSPACE_STATUS_TONES } from '../../../components/platform-center/workspaces/workspaces'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'

const { t, te } = useI18n()
const route = useRoute()
const { can } = useAccess()
const id = computed(() => String(route.params.id))
const backTo = computed(() => safeReturnTo(route.query.returnTo, WORKSPACES_PATH, [WORKSPACES_PATH]))
const { data, error, status, refresh } = usePlatformCenterApi(() => `/workspaces/${encodeURIComponent(id.value)}/state`, platformWorkspaceStateSchema)
const loading = computed(() => status.value === 'idle' || status.value === 'pending')
const title = computed(() => data.value?.name ?? (loading.value ? '' : t('platformCenterWorkspaces.record')))
const canReadBackups = computed(() => can('platform_center.backups.read'))
const auditTo = computed(() => customerAuditTo(data.value?.customer_id ?? null, can('platform_center.audit.read')))
const canWithdraw = computed(() => can('platform_center.workspaces.deletion.withdraw'))
/** A provisioning stage or status in words; one the centre has no word for is shown as the control plane wrote it. */
function provisioningText(group: 'stages' | 'status', value: string) {
  const key = group === 'status' ? `platformCenterWorkspaces.status.${value}` : `platformCenterWorkspaces.provisioning.stages.${value}`
  return te(key) ? t(key) : value
}
</script>

<template>
  <SharedRecordPage :title="title" :back-to="backTo" :loading="loading" :error="error" :keep-content="Boolean(data)" aside-first @retry="refresh">
    <template v-if="data" #tags><SharedStatusBadge :tone="WORKSPACE_STATUS_TONES[data.status]" :label="t(`platformCenterWorkspaces.status.${data.status}`)" /></template>
    <template #actions>
      <SupportVisitAction :workspace="data ?? null" :expected-workspace-id="id" :current="status === 'success' && !error" />
      <UButton v-if="auditTo" :to="auditTo" color="neutral" variant="outline" icon="i-lucide-scroll-text" :label="t('platformCenterWorkspaces.auditLink')" />
    </template>
    <template v-if="data" #aside>
      <SharedPropertiesPanel :title="t('platformCenterWorkspaces.properties.title')">
        <SharedPropertyRow :label="t('platformCenterWorkspaces.properties.id')"><bdi dir="ltr" class="break-all">{{ data.id }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t('platformCenterWorkspaces.columns.mode')" :value="t(`platformCenterWorkspaces.mode.${data.commercial_mode}`)" />
        <SharedPropertyRow :label="t('platformCenterWorkspaces.columns.hosting')" :value="t(`platformCenterWorkspaces.hosting.${data.hosting_model}`)" />
        <SharedPropertyRow :label="t('platformCenterWorkspaces.properties.inventoryTarget')"><bdi>{{ data.inventory_target }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t('platformCenterWorkspaces.properties.catalogVersion')" :value="data.catalog_version" />
        <SharedPropertyRow :label="t('platformCenterWorkspaces.properties.catalogTier')" :value="data.catalog_tier" />
        <SharedPropertyRow :label="t('platformCenterWorkspaces.properties.policyRevision')" :value="data.policy_revision" />
        <SharedPropertyRow :label="t('platformCenterWorkspaces.properties.operations')" :value="t(`platformCenterWorkspaces.properties.${data.operations_enabled ? 'enabled' : 'disabled'}`)" />
        <SharedPropertyRow :label="t('platformCenterWorkspaces.columns.healthChecked')" :value="data.health_checked_at ? formatLiwanDateTime(data.health_checked_at) : null" />
        <SharedPropertyRow :label="t('platformCenterWorkspaces.properties.createdAt')" :value="formatLiwanDateTime(data.created_at)" />
        <SharedPropertyRow :label="t('platformCenterWorkspaces.properties.customerId')"><bdi v-if="data.customer_id" dir="ltr" class="break-all">{{ data.customer_id }}</bdi><span v-else>{{ t('platformCenterWorkspaces.none') }}</span></SharedPropertyRow>
      </SharedPropertiesPanel>
    </template>
    <template v-if="data">
      <SharedPropertiesPanel v-if="data.provisioning" :title="t('platformCenterWorkspaces.provisioning.title')">
        <SharedPropertyRow :label="t('platformCenterWorkspaces.columns.status')" :value="provisioningText('status', data.provisioning.status)" />
        <SharedPropertyRow :label="t('platformCenterWorkspaces.provisioning.stage')" :value="provisioningText('stages', data.provisioning.stage)" />
        <SharedPropertyRow v-if="data.provisioning.error_code" :label="t('platformCenterWorkspaces.provisioning.errorCode')"><bdi dir="ltr">{{ data.provisioning.error_code }}</bdi></SharedPropertyRow>
        <SharedPropertyRow v-if="data.provisioning.job_id" :label="t('platformCenterWorkspaces.provisioning.job')">
          <NuxtLink :to="operationTo({ id: data.provisioning.job_id, source: 'shared' }, route.fullPath)" class="text-highlighted hover:underline"><bdi dir="ltr" class="break-all">{{ data.provisioning.job_id }}</bdi></NuxtLink>
        </SharedPropertyRow>
      </SharedPropertiesPanel>
      <WorkspacePolicy :desired="data.desired_policy" :observed="data.observed_policy" />
      <WorkspaceOperations :workspace-id="data.id" :available="data.available_operations" :operations="data.recent_operations" />
      <WorkspaceBackups v-if="canReadBackups && data.hosting_model === 'shared_managed'" :workspace-id="data.id" />
      <WorkspaceWithdraw v-if="canWithdraw && data.customer_id && data.status !== 'deleted'" :customer-id="data.customer_id" @withdrawn="refresh" />
    </template>
  </SharedRecordPage>
</template>
