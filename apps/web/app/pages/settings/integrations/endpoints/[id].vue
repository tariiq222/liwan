<script setup lang="ts">
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import IntegrationDeliveriesCard from '@/components/settings/IntegrationDeliveriesCard.vue'
import IntegrationEndpointDetails from '@/components/settings/IntegrationEndpointDetails.vue'
import { ApiError } from '@/composables/useApi'
import { useIntegrationEndpoints, useIntegrationEventTypes } from '@/composables/useIntegrationEndpoints'
import { ENDPOINT_STATE_TONE } from '@/utils/integrationEndpoints'

// One outbound endpoint as a page of its own. Reading needs integrations.read; every action needs integrations.manage;
// its delivery log needs integrations.log.read. The list answer already carries every endpoint of the company, so the
// page finds its endpoint there.
const BACK_TO = '/settings/integrations'
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const forbidden = computed(() => !can('integrations.read'))
const endpoints = useIntegrationEndpoints(() => !forbidden.value)
const eventTypes = useIntegrationEventTypes(() => !forbidden.value && can('integrations.manage'))
const record = computed(() => endpoints.data.value?.items.find(item => item.id === id.value))
const pageError = computed(() => endpoints.error.value ?? (!forbidden.value && !endpoints.isLoading.value && !record.value ? new ApiError(404, 'not_found', t('integrations.endpoints.record.notFound')) : null))
const tags = computed<PageHeaderTag[]>(() => (record.value
  ? [statusTag({ tone: ENDPOINT_STATE_TONE[record.value.state], label: t(`integrations.endpoints.state.${record.value.state}`) }, 'integration-endpoint-state-tag')]
  : []))
</script>

<template>
  <SharedRecordPage
    :keep-content="!!record"
    :title="record?.name ?? ''"
    :tags="tags"
    :back-to="BACK_TO"
    :back-label="t('integrations.endpoints.record.back')"
    :loading="endpoints.isLoading.value"
    :error="pageError"
    @retry="endpoints.refetch()"
  >
    <SharedForbiddenState v-if="forbidden" :description="t('integrations.errors.forbidden')" />
    <div v-else-if="record" class="grid gap-(--liwan-gap-card)">
      <IntegrationEndpointDetails :endpoint="record" :event-types="eventTypes.data.value?.items ?? []" :can-manage="can('integrations.manage')" @deleted="navigateTo(BACK_TO, { replace: true })" />
      <IntegrationDeliveriesCard v-if="can('integrations.log.read')" :endpoint-id="record.id" :can-redeliver="can('integrations.manage')" />
    </div>
  </SharedRecordPage>
</template>
