<script setup lang="ts">
import { BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import { platformOperationDetailSchema } from '@liwan/commercial-contracts/platform/read'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import {
  operationBackTo, operationNeedsAttention, operationStatusTone, workspaceTo,
} from '../../../components/platform-center/operations/operationView'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'

const { t } = useI18n()
const route = useRoute()
const hydrated = useHydrated()
const id = computed(() => String(route.params.id))
const source = computed(() => route.query.source === 'shared' ? 'shared' : 'legacy')
const backTo = computed(() => operationBackTo(route.query.returnTo))
const { data, error, status, refresh } = usePlatformCenterApi(() => `/operations/${encodeURIComponent(id.value)}`, platformOperationDetailSchema, {
  query: () => ({ source: source.value }),
  lazy: true,
})
const loading = computed(() => status.value === 'pending')
const statusLabel = (value: string) => t(`platformCenterOperations.status.${value}`, value)
const typeLabel = (type: string) => t(`platformCenterOperations.types.${type}`, type)
const stageLabel = (stage: string) => t(`platformCenterOperations.stages.${stage}`, stage)
const at = (value: string) => formatDateTime(value, BUSINESS_TIME_ZONE)
const updatedAt = computed(() => data.value?.last_event_at ?? data.value?.updated_at ?? null)
const reason = computed(() => {
  if (!data.value?.reason) return ''
  return data.value.source === 'shared' ? t(`platformCenterOperations.reasons.${data.value.reason}`, data.value.reason) : data.value.reason
})
const retryFact = computed(() => {
  if (!data.value) return ''
  if (data.value.retry.allowed) return t('platformCenterOperations.retry.allowed')
  return t(`platformCenterOperations.retry.${data.value.retry.reason ?? 'refused'}`)
})
</script>

<template>
  <SharedRecordPage
    :title="data ? typeLabel(data.type) : t('platformCenterOperations.details')"
    :back-to="backTo" :back-label="t('platformCenterOperations.title')"
    :loading="loading" :keep-content="!!data" :error="error" @retry="refresh()"
  >
    <template #actions>
      <UButton color="neutral" variant="outline" icon="i-lucide-refresh-cw" :loading="loading" :disabled="!hydrated" :label="t('platformCenterOperations.refresh')" @click="refresh()" />
    </template>

    <template v-if="data" #summary>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
        <SharedStatusBadge :tone="operationStatusTone(data.status)" :label="statusLabel(data.status)" />
        <span class="text-sm text-muted">{{ t('platformCenterOperations.stage') }}: {{ stageLabel(data.stage) }}</span>
        <SharedStatusBadge tone="neutral" :label="t('platformCenter.common.readOnly')" />
      </div>
    </template>

    <div v-if="data" class="space-y-(--liwan-gap-section)">
      <p v-if="reason" class="text-sm text-muted">{{ reason }}</p>
      <UAlert v-if="data.source === 'shared'" color="info" variant="subtle" :title="t('platformCenterOperations.sharedExecution')" :description="t('platformCenterOperations.sharedExecutionHint')" />
      <UAlert v-if="operationNeedsAttention(data)" color="warning" variant="subtle" :title="t(data.deployment_incomplete ? 'platformCenterOperations.deploymentIncomplete' : 'platformCenterOperations.needsAttention')" :description="t('platformCenterOperations.reconcileHint')" />
      <UAlert v-if="data.backup_unverified" color="warning" variant="subtle" :title="t('platformCenterOperations.backupUnverified')" :description="t('platformCenterOperations.backupUnverifiedHint')" />

      <SharedRecordSection v-if="data.publication" variant="panel" :title="t('platformCenterOperations.publication.title')">
        <p class="text-sm">{{ t(`platformCenterOperations.publication.states.${data.publication.status}`) }}</p>
        <UAlert v-if="data.publication.code" class="mt-3" color="warning" variant="subtle" :title="t(data.publication.code === 'commercial_reconciliation_pending' ? 'platformCenterOperations.publication.reconcile' : 'platformCenterOperations.publication.failure')" />
      </SharedRecordSection>

      <SharedRecordSection v-if="data.recovery" variant="panel" :title="t('platformCenterOperations.recovery.title')">
        <p class="text-sm">{{ t(`platformCenterOperations.recovery.states.${data.recovery.state}`) }}</p>
        <p class="mt-1 text-xs text-muted">{{ t('platformCenterOperations.requestedAt') }} <bdi>{{ at(data.recovery.requested_at) }}</bdi></p>
      </SharedRecordSection>

      <SharedRecordSection v-if="data.abandonment" variant="panel" :title="t('platformCenterOperations.abandonment.title')">
        <p class="text-sm">{{ t(`platformCenterOperations.abandonment.states.${data.abandonment.state}`) }}</p>
        <p class="mt-1 text-xs text-muted">{{ t('platformCenterOperations.requestedAt') }} <bdi>{{ at(data.abandonment.requested_at) }}</bdi></p>
      </SharedRecordSection>

      <SharedRecordSection variant="panel" :title="t('platformCenterOperations.retry.title')" :description="t('platformCenterOperations.retry.hint')">
        <p class="text-sm">{{ retryFact }}</p>
      </SharedRecordSection>

      <SharedRecordSection variant="panel" :title="t('platformCenterOperations.events')">
        <ol v-if="data.events.length" class="grid gap-3">
          <li v-for="(event, index) in data.events" :key="`${event.at}:${index}`" class="border-s-2 border-default ps-3">
            <p class="flex flex-wrap items-center gap-2 font-medium">{{ stageLabel(event.stage) }} <SharedStatusBadge :tone="operationStatusTone(event.status)" :label="statusLabel(event.status)" /></p>
            <time class="text-xs text-muted" :datetime="event.at">{{ at(event.at) }}</time>
          </li>
        </ol>
        <p v-else class="text-sm text-muted">{{ t('platformCenterOperations.noEvents') }}</p>
      </SharedRecordSection>
    </div>

    <template #aside>
      <SharedPropertiesPanel v-if="data">
        <SharedPropertyRow :label="t('platformCenterOperations.workspace')">
          <NuxtLink :to="workspaceTo(data.workspace_id)" class="text-primary underline"><bdi>{{ data.workspace_name ?? data.workspace_id }}</bdi></NuxtLink>
        </SharedPropertyRow>
        <SharedPropertyRow :label="t('platformCenterOperations.created')" :value="at(data.created_at)" />
        <SharedPropertyRow v-if="updatedAt" :label="t('platformCenterOperations.updated')" :value="at(updatedAt)" />
        <SharedPropertyRow :label="t('platformCenterOperations.source')" :value="t(`platformCenterOperations.sources.${data.source}`)" />
        <SharedPropertyRow :label="t('platformCenterOperations.operationId')"><bdi dir="ltr" class="break-all">{{ data.id }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t('platformCenterOperations.requestId')"><bdi dir="ltr" class="break-all">{{ data.request_id }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t('platformCenterOperations.workspaceId')"><bdi dir="ltr" class="break-all">{{ data.workspace_id }}</bdi></SharedPropertyRow>
        <SharedPropertyRow v-if="data.customer_id" :label="t('platformCenterOperations.customerId')"><bdi dir="ltr" class="break-all">{{ data.customer_id }}</bdi></SharedPropertyRow>
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
</template>
