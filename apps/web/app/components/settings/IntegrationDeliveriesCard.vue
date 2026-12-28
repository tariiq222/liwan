<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { IntegrationDelivery, IntegrationDeliveryStatus } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { DELIVERY_PAGE_SIZE, useIntegrationDeliveries, useIntegrationEndpoints, useRedeliverIntegrationDelivery, type DeliveryFilters } from '@/composables/useIntegrationEndpoints'
import { DELIVERY_STATUS_TONE, canRedeliverTo, deliveryErrorLabel, eventIdFilter, integrationEventTypeLabel, shortEventId } from '@/utils/integrationEndpoints'
import { integrationErrorText } from '@/utils/integrationLabels'

// The delivery log: one row per attempt to send an event to an endpoint (automatic or manual), newest first. It holds
// event ids and the failure class of each attempt, never the body, the secret or the signature. The page renders this
// card only for a caller who holds `integrations.log.read` and the server enforces it again. On an endpoint's own page
// `endpointId` narrows the log to that endpoint. A row's Redeliver sends its event again now (needs integrations.manage
// and an active endpoint); it adds a manual row with the same event id, so a receiver that dedupes on it sees one event.
const props = defineProps<{ canRedeliver: boolean; endpointId?: number }>()
const { t, te } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const canReadEndpoints = computed(() => can('integrations.read'))
const idBase = useId()
const toast = useToast()

// The filter chips hold strings: '' is "all".
const status = ref('')
const endpointFilter = ref('')
const eventText = ref('')
const page = ref(1)
watch([status, endpointFilter, eventText], () => { page.value = 1 })
const eventId = computed(() => eventIdFilter(eventText.value))
const eventTextPartial = computed(() => eventText.value.trim() !== '' && eventId.value === undefined)
const filters = computed<DeliveryFilters>(() => ({
  endpoint_id: props.endpointId ?? (endpointFilter.value ? Number(endpointFilter.value) : undefined),
  event_id: eventId.value,
  status: (status.value || undefined) as IntegrationDeliveryStatus | undefined,
  page: page.value,
}))
const activeCount = computed(() => [status, endpointFilter, eventText].filter(filter => Boolean(filter.value)).length)
function clearFilters() {
  for (const filter of [status, endpointFilter, eventText]) filter.value = ''
}

const deliveries = useIntegrationDeliveries(filters)
const rows = computed(() => deliveries.data.value?.items ?? [])
const pages = computed(() => Math.max(1, Math.ceil((deliveries.data.value?.total ?? 0) / DELIVERY_PAGE_SIZE)))
// The endpoints name the rows and say which are active; a caller without integrations.read gets no names and the server decides a redeliver.
const endpoints = useIntegrationEndpoints(canReadEndpoints)
const endpointOf = (id: number) => endpoints.data.value?.items.find(item => item.id === id)
const endpointItems = computed(() => [{ value: '', label: t('integrations.endpoints.deliveries.filters.all') }, ...(endpoints.data.value?.items ?? []).map(item => ({ value: String(item.id), label: item.name }))])
const statusItems = computed(() => [{ value: '', label: t('integrations.endpoints.deliveries.filters.all') }, ...(['delivered', 'failed'] as const).map(value => ({ value, label: t(`integrations.endpoints.deliveries.status.${value}`) }))])

const redeliver = useRedeliverIntegrationDelivery()
const failure = ref('')
async function redeliverRow(row: IntegrationDelivery) {
  if (redeliver.isPending.value) return
  failure.value = ''
  try {
    const sent = await redeliver.mutateAsync(row.id)
    toast.add(sent.status === 'delivered'
      ? { title: t('integrations.endpoints.deliveries.redelivered'), color: 'success' }
      : { title: t('integrations.endpoints.deliveries.redeliverFailed', { error: sent.error ? deliveryErrorLabel(sent.error, t, te) : '' }), color: 'warning' })
  } catch (error) {
    failure.value = integrationErrorText(error, t)
  }
}

const columns = computed<TableColumn<IntegrationDelivery>[]>(() => [
  { accessorKey: 'attempted_at', header: t('integrations.endpoints.deliveries.columns.time') },
  ...(props.endpointId === undefined ? [{ accessorKey: 'endpoint_id', header: t('integrations.endpoints.deliveries.columns.endpoint') } as TableColumn<IntegrationDelivery>] : []),
  { accessorKey: 'event_type', header: t('integrations.endpoints.deliveries.columns.event') },
  { accessorKey: 'attempt', header: t('integrations.endpoints.deliveries.columns.attempt') },
  { accessorKey: 'status', header: t('integrations.endpoints.deliveries.columns.status') },
  { accessorKey: 'http_status', header: t('integrations.endpoints.deliveries.columns.http') },
  { accessorKey: 'duration_ms', header: t('integrations.endpoints.deliveries.columns.duration') },
  { accessorKey: 'error', header: t('integrations.endpoints.deliveries.columns.error') },
  { accessorKey: 'next_attempt_at', header: t('integrations.endpoints.deliveries.columns.next') },
  ...(props.canRedeliver ? [{ id: 'actions', header: t('integrations.endpoints.deliveries.columns.actions') } as TableColumn<IntegrationDelivery>] : []),
])
</script>

<template>
  <SharedRecordSection id="deliveries" variant="list" class="liwan-settings-anchor" :title="t('integrations.endpoints.deliveries.title')" :description="t('integrations.endpoints.deliveries.hint')" data-testid="integration-deliveries">
    <div class="grid gap-3 p-(--liwan-card-pad-dense)">
      <SharedFilterBar :active-count="activeCount" @clear="clearFilters">
        <template #search>
          <UInput v-model="eventText" type="search" dir="ltr" icon="i-lucide-search" :placeholder="t('integrations.endpoints.deliveries.search')" :aria-label="t('integrations.endpoints.deliveries.search')" :aria-describedby="eventTextPartial ? `${idBase}-partial` : undefined" data-testid="integration-deliveries-search" />
        </template>
        <SharedFilterChoice v-model="status" :label="t('integrations.endpoints.deliveries.filters.status')" :items="statusItems" />
        <SharedFilterChoice v-if="endpointId === undefined && canReadEndpoints" v-model="endpointFilter" :label="t('integrations.endpoints.deliveries.filters.endpoint')" :items="endpointItems" />
        <template #actions>
          <UButton color="neutral" variant="outline" icon="i-lucide-refresh-cw" :disabled="!hydrated || deliveries.isFetching.value" :loading="deliveries.isFetching.value" :label="t('integrations.endpoints.deliveries.refresh')" data-testid="integration-deliveries-refresh" @click="deliveries.refetch()" />
        </template>
      </SharedFilterBar>
      <p v-if="eventTextPartial" :id="`${idBase}-partial`" class="text-sm text-muted" data-testid="integration-deliveries-partial">{{ t('integrations.endpoints.deliveries.searchPartial') }}</p>
      <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="integration-deliveries-error" />
    </div>
    <SharedDataTable
      bare :rows="rows" :columns="columns" row-key="id" :page="page" :pages="pages"
      :caption="t('integrations.endpoints.deliveries.title')" :loading="deliveries.isLoading.value" :error="deliveries.error.value"
      :empty-text="t(activeCount ? 'integrations.endpoints.deliveries.emptyFiltered' : 'integrations.endpoints.deliveries.empty')" empty-icon="i-lucide-send"
      @update:page="page = $event" @retry="deliveries.refetch()"
    >
      <template #attempted_at-cell="{ row }">{{ formatDateTime(row.original.attempted_at) }}</template>
      <template #endpoint_id-cell="{ row }">
        <NuxtLink v-if="endpointOf(row.original.endpoint_id)" :to="`/settings/integrations/endpoints/${row.original.endpoint_id}`" class="hover:underline">{{ endpointOf(row.original.endpoint_id)?.name }}</NuxtLink>
        <span v-else>{{ row.original.endpoint_id }}</span>
      </template>
      <template #event_type-cell="{ row }">
        <div class="grid min-w-0 gap-0.5">
          <span>{{ integrationEventTypeLabel(row.original.event_type, t, te) }}</span>
          <bdi class="text-xs text-muted" dir="ltr" :title="row.original.event_id">{{ shortEventId(row.original.event_id) }}</bdi>
        </div>
      </template>
      <template #attempt-cell="{ row }">
        <span class="inline-flex flex-wrap items-center gap-1.5">
          {{ row.original.attempt }}
          <SharedStatusBadge v-if="row.original.manual" size="sm" tone="neutral" :label="t('integrations.endpoints.deliveries.manual')" />
        </span>
      </template>
      <template #status-cell="{ row }"><SharedStatusBadge :tone="DELIVERY_STATUS_TONE[row.original.status]" :label="t(`integrations.endpoints.deliveries.status.${row.original.status}`)" /></template>
      <template #http_status-cell="{ row }"><bdi dir="ltr">{{ row.original.http_status ?? t('integrations.endpoints.deliveries.none') }}</bdi></template>
      <template #duration_ms-cell="{ row }"><bdi dir="ltr">{{ t('integrations.endpoints.deliveries.durationMs', { ms: row.original.duration_ms }) }}</bdi></template>
      <template #error-cell="{ row }">{{ row.original.error ? deliveryErrorLabel(row.original.error, t, te) : t('integrations.endpoints.deliveries.none') }}</template>
      <template #next_attempt_at-cell="{ row }">{{ row.original.next_attempt_at ? formatDateTime(row.original.next_attempt_at) : t('integrations.endpoints.deliveries.none') }}</template>
      <template #actions-cell="{ row }">
        <div class="grid justify-items-start gap-1">
          <UButton size="sm" color="neutral" variant="outline" icon="i-lucide-send" :disabled="!hydrated || redeliver.isPending.value || !canRedeliverTo(endpointOf(row.original.endpoint_id))" :aria-describedby="canRedeliverTo(endpointOf(row.original.endpoint_id)) ? undefined : `${idBase}-blocked-${row.original.id}`" :label="t('integrations.endpoints.deliveries.redeliver')" :data-testid="`integration-delivery-redeliver-${row.original.id}`" @click="redeliverRow(row.original)" />
          <span v-if="!canRedeliverTo(endpointOf(row.original.endpoint_id))" :id="`${idBase}-blocked-${row.original.id}`" class="text-xs text-muted" :data-testid="`integration-delivery-blocked-${row.original.id}`">{{ t('integrations.endpoints.deliveries.redeliverBlocked') }}</span>
        </div>
      </template>
    </SharedDataTable>
  </SharedRecordSection>
</template>
