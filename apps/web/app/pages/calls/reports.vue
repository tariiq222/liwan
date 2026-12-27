<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { TelephonyQueueReportSchema } from '@liwan/contracts'
import type { KpiTile } from '@liwan/ui/app/utils/kpiTile'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { reportCompanyContext, reportCsv, reportFilters } from '@/components/telephony/queueReport'
import TelephonyQueueReportTable from '@/components/telephony/TelephonyQueueReportTable.vue'
import TelephonyReportSchedulesCard from '@/components/telephony/TelephonyReportSchedulesCard.vue'
import { TELEPHONY_QUEUES_FEATURE, useTelephonyQueuesQuery } from '@/composables/telephony/queuePresentation'
import { hasFeature } from '@/modules/registry'
import { canView } from '@/utils/accessPolicy'
import { saveBlob } from '@/utils/saveBlob'

const { t, n } = useI18n()
const { me } = useMe()
const { $api } = useApi()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const today = formatDate(new Date(), me.value?.tz || 'Asia/Riyadh').slice(1, -1).split('/').reverse().join('-')
const allowed = computed(() => canView(me.value, 'telephony.supervise') && hasFeature(me.value, TELEPHONY_QUEUES_FEATURE))
const companyContext = computed(() => reportCompanyContext(route.query.companyId, me.value?.company.id))
const intendedCompany = computed(() => me.value?.companies.find(company => String(company.id) === route.query.companyId)?.name ?? String(route.query.companyId ?? ''))
const companyBlocked = computed(() => companyContext.value === 'invalid' || companyContext.value === 'mismatch')
const canRead = computed(() => allowed.value && !companyBlocked.value)
const filters = computed(() => reportFilters(route.query, today))
const report = useQuery({
  queryKey: ['telephony', 'queue-report', filters],
  enabled: canRead,
  queryFn: ({ signal }) => $api('/api/v1/telephony/queue-report', { query: filters.value, schema: TelephonyQueueReportSchema, signal }),
})
const queues = useTelephonyQueuesQuery(canRead)
const data = computed(() => canRead.value ? report.data.value : undefined)
const queueItems = computed(() => [{ value: 'all', label: t('telephony.calls.allQueues') }, ...(queues.data.value?.items ?? []).map(queue => ({ value: String(queue.id), label: queue.name }))])
const queueRows = computed(() => data.value?.byQueue.map(row => ({ ...row, key: String(row.queue.id), name: row.queue.name })) ?? [])
const agentRows = computed(() => data.value?.byAgent.map(row => ({ ...row, key: String(row.agent?.id ?? 0), name: row.agent?.name ?? t('telephony.reports.unassigned') })) ?? [])
const dateRows = computed(() => data.value?.byDate.map(row => ({ ...row, key: row.date, name: formatDate(row.date) })) ?? [])
const activeCount = computed(() => [route.query.from, route.query.to, filters.value.queueId, filters.value.user_id].filter(Boolean).length)
const tiles = computed(() => {
  const summary = data.value?.summary
  if (!summary) return []
  return (['total', 'answered', 'abandoned', 'averageWaitSeconds', 'averageTalkSeconds', 'recordingsAvailable'] as const).map<KpiTile>(id => ({
    id, label: t(`telephony.reports.${id}`), value: summary[id] === null ? t('telephony.reports.unavailable') : n(summary[id]!, { numberingSystem: 'latn', maximumFractionDigits: 1 }),
    hint: t('telephony.reports.denominator', { count: id === 'averageWaitSeconds' ? summary.waitCount : id === 'averageTalkSeconds' ? summary.talkCount : summary.total }),
    icon: id === 'recordingsAvailable' ? 'i-lucide-mic' : 'i-lucide-phone', tone: 'neutral' as const,
  }))
})
function update(patch: Record<string, string | undefined>) {
  if (hydrated.value && canRead.value) void router.replace({ query: { ...route.query, ...patch } })
}
function setAgent(value: number | number[] | null) {
  update({ user_id: typeof value === 'number' ? String(value) : undefined })
}
function exportCsv() {
  if (!canRead.value || !hydrated.value || !data.value || report.isFetching.value || report.isError.value) return
  saveBlob(new Blob([reportCsv(data.value, t)], { type: 'text/csv;charset=utf-8' }), `queue-report-${filters.value.from}-${filters.value.to}.csv`)
}
</script>

<template>
  <SharedListPage :title="t('telephony.reports.title')" :description="t('telephony.reports.description')" kpi-toggle>
    <template v-if="canRead && data" #actions>
      <UButton icon="i-lucide-download" color="neutral" variant="outline" :disabled="!hydrated || report.isFetching.value || report.isError.value" :label="t('telephony.reports.export')" @click="exportCsv" />
    </template>
    <SharedEmptyState v-if="companyBlocked" bordered icon="i-lucide-building-2" :title="t('telephony.reports.companyContextTitle')" :description="companyContext === 'invalid' ? t('telephony.reports.companyInvalid') : t('telephony.reports.companyMismatch', { company: intendedCompany })" />
    <SharedForbiddenState v-else-if="!allowed" :description="t('telephony.reports.forbidden')" />
    <div v-else class="liwan-page-stack">
      <TelephonyReportSchedulesCard />
      <SharedListCard>
        <template #filters>
          <SharedFilterBar embedded :active-count="activeCount" :disabled="!hydrated" @clear="update({ from: undefined, to: undefined, queueId: undefined, user_id: undefined })">
            <SharedFilterField :label="t('telephony.reports.from')" for="queue-report-from">
              <SharedDateField id="queue-report-from" :model-value="filters.from" :max-value="filters.to" :disabled="!hydrated" @update:model-value="update({ from: $event ?? undefined })" />
            </SharedFilterField>
            <SharedFilterField :label="t('telephony.reports.to')" for="queue-report-to">
              <SharedDateField id="queue-report-to" :model-value="filters.to" :min-value="filters.from" :disabled="!hydrated" @update:model-value="update({ to: $event ?? undefined })" />
            </SharedFilterField>
            <SharedFilterField :label="t('telephony.calls.queue')" for="queue-report-queue">
              <USelect id="queue-report-queue" class="w-full md:w-48" :model-value="filters.queueId ? String(filters.queueId) : 'all'" :items="queueItems" :disabled="!hydrated" @update:model-value="update({ queueId: $event === 'all' ? undefined : String($event) })" />
            </SharedFilterField>
            <SharedFilterField :label="t('telephony.column.user')" for="queue-report-agent">
              <SharedPersonPicker id="queue-report-agent" class="w-full md:w-48" :model-value="filters.user_id ?? null" value-key="user_id" :disabled="!hydrated" @update:model-value="setAgent" />
            </SharedFilterField>
          </SharedFilterBar>
        </template>
        <p class="p-(--liwan-card-pad) text-sm text-muted">{{ t('telephony.reports.method') }}<span v-if="filters.timeZone !== undefined" class="mt-2 block">{{ t('telephony.reports.timezone') }}: <bdi>{{ filters.timeZone }}</bdi></span></p>
      </SharedListCard>
      <SharedPageState :loading="report.isLoading.value" :error="report.error.value" @retry="report.refetch()">
        <template v-if="data">
          <SharedKpiStrip :tiles="tiles" :label="t('telephony.reports.summary')" />
          <SharedEmptyState v-if="data.summary.total === 0" icon="i-lucide-chart-column" :title="t('telephony.reports.empty')" bordered />
          <template v-else>
            <TelephonyQueueReportTable :rows="queueRows" :title="t('telephony.reports.byQueue')" />
            <TelephonyQueueReportTable :rows="agentRows" :title="t('telephony.reports.byAgent')" />
            <TelephonyQueueReportTable :rows="dateRows" :title="t('telephony.reports.byDate')" />
          </template>
        </template>
      </SharedPageState>
    </div>
  </SharedListPage>
</template>
