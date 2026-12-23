<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import { useDocumentVisibility, useTimestamp } from '@vueuse/core'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  TelephonyAgentListSchema,
  TelephonyAgentSchema,
  TelephonyBreakReasonListSchema,
  TelephonySupervisionSchema,
  type TelephonyAgent,
  type TelephonyAgentList,
} from '@liwan/contracts'
import { callTime } from '@/components/telephony/callPresentation'
import { TELEPHONY_BREAK_REASONS_KEY, TELEPHONY_QUEUES_FEATURE, useTelephonySettingsQuery } from '@/composables/telephony/queuePresentation'
import { AGENT_STATUS_TONE, agentStatusOptions, agentStatusValue, agentStatusWrite } from '@/composables/telephony/useAgentStatus'
import { ApiError } from '@/composables/useApi'
import { canUse, hasFeature } from '@/modules/registry'
import { canView } from '@/utils/accessPolicy'

/**
 * The supervisor's view of the agents: each extension of the company with its status, its queues and whether its phone
 * is connected. The supervisor changes a status in the row, with a break reason, unless the tenant's policy leaves it
 * to the agent (the server answers 403); then the statuses are shown read-only with who sets them.
 */
const AGENTS_KEY = ['telephony', 'agents'] as const
// Statuses change from the agents' side too, so the page reads them again while it is open.
const REFRESH_MS = 15_000

const { t } = useI18n()
const { $api } = useApi()
const { me } = useMe()
const hydrated = useHydrated()
const queryClient = useQueryClient()

const queuePage = ref(1)
const queuePageSize = 20
const visibility = useDocumentVisibility()
const now = useTimestamp({ interval: 1000 })
const queueEnabled = computed(() => canView(me.value, 'telephony.supervise') && hasFeature(me.value, TELEPHONY_QUEUES_FEATURE) && visibility.value === 'visible')
const supervision = useQuery({
  queryKey: computed(() => ['telephony', 'supervision', queuePage.value]),
  enabled: queueEnabled,
  refetchInterval: computed(() => visibility.value === 'visible' ? REFRESH_MS : false),
  refetchIntervalInBackground: false,
  queryFn: ({ signal }) => $api('/api/v1/telephony/supervision', {
    query: { limit: queuePageSize, offset: (queuePage.value - 1) * queuePageSize }, schema: TelephonySupervisionSchema, signal,
  }),
})
const queuePages = computed(() => Math.max(queuePage.value, Math.ceil((supervision.data.value?.total ?? 0) / queuePageSize)))

const agents = useQuery({
  queryKey: AGENTS_KEY,
  refetchInterval: REFRESH_MS,
  queryFn: ({ signal }) => $api('/api/v1/telephony/agents', { schema: TelephonyAgentListSchema, signal }),
})
const reasons = useQuery({
  queryKey: TELEPHONY_BREAK_REASONS_KEY,
  queryFn: ({ signal }) => $api('/api/v1/telephony/break-reasons', { schema: TelephonyBreakReasonListSchema, signal }),
})
const settings = useTelephonySettingsQuery()

const items = computed(() => agents.data.value?.items ?? [])
const savingId = ref<number | null>(null)
const failure = ref('')
const refused = ref(false)
const managedByAgent = computed(() => refused.value || settings.data.value?.agentStatusPolicy === 'agent')
const writable = computed(() => canUse(me.value, 'telephony.supervise', true) && hasFeature(me.value, TELEPHONY_QUEUES_FEATURE, true))
const locked = computed(() => !hydrated.value || !writable.value || !settings.data.value || managedByAgent.value || savingId.value !== null)

const agentName = (agent: TelephonyAgent) => agent.user?.name || agent.extension.userName || agent.extension.number
const statusItems = (agent: TelephonyAgent) => agentStatusOptions(t, reasons.data.value?.items ?? [], agent.breakReason)
const deviceKey = (agent: TelephonyAgent) => {
  if (agent.deviceRegistered === null) return 'telephony.agent.deviceUnknown'
  return agent.deviceRegistered ? 'telephony.agent.deviceRegistered' : 'telephony.agent.deviceUnregistered'
}
const deviceTone = (agent: TelephonyAgent) => (agent.deviceRegistered ? 'success' : 'neutral')
const changedAt = (agent: TelephonyAgent) => callTime(agent.statusChangedAt, me.value?.tz)

async function setStatus(agent: TelephonyAgent, value: string) {
  const body = agentStatusWrite(value)
  if (!body || locked.value || value === agentStatusValue(agent)) return
  failure.value = ''
  savingId.value = agent.extension.id
  try {
    const written = await $api(`/api/v1/telephony/agents/${agent.extension.id}/status`, { method: 'PUT', body, schema: TelephonyAgentSchema })
    await queryClient.cancelQueries({ queryKey: AGENTS_KEY })
    queryClient.setQueryData<TelephonyAgentList>(AGENTS_KEY, current => current && {
      ...current,
      items: current.items.map(item => (item.extension.id === written.extension.id ? written : item)),
    })
  } catch (error) {
    if (error instanceof ApiError && error.status === 403) refused.value = true
    else failure.value = error instanceof ApiError ? error.message : t('errors.generic')
  } finally {
    savingId.value = null
  }
}

const columns = computed<TableColumn<TelephonyAgent>[]>(() => [
  { id: 'name', header: t('telephony.agent.name'), meta: { title: true, class: { th: 'min-w-40 text-start', td: 'max-w-0' } } },
  { id: 'extension', header: t('telephony.agent.extension'), meta: { class: { th: 'w-24 text-start', td: 'w-24 whitespace-nowrap' } } },
  { id: 'queues', header: t('telephony.agent.queues'), meta: { class: { th: 'text-start', td: 'text-start' } } },
  { id: 'status', header: t('telephony.column.state'), meta: { class: { th: 'w-56 text-start', td: 'w-56' } } },
  { id: 'device', header: t('telephony.agent.phone'), meta: { class: { th: 'w-40 text-start', td: 'w-40 whitespace-nowrap' } } },
  { id: 'changedAt', header: t('telephony.agent.changedAt'), meta: { class: { th: 'w-44 text-start', td: 'w-44 whitespace-nowrap' } } },
])
</script>

<template>
  <SharedListPage :title="t('telephony.agent.title')" :description="t('telephony.agent.description')">
    <UAlert v-if="managedByAgent" color="neutral" variant="subtle" icon="i-lucide-info" :title="t('telephony.agent.managedByAgent')" data-testid="agents-managed-by-agent" />
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="t('app.saveFailed')" :description="failure" data-testid="agents-error" />

    <TelephonyQueueOverview
      :snapshot="supervision.data.value"
      :loading="supervision.isFetching.value"
      :error="supervision.isError.value"
      :now="now"
      :time-zone="me?.tz"
      @retry="supervision.refetch()"
    >
      <template #footer>
        <SharedListFooter
          v-if="queuePages > 1"
          :count-label="supervision.data.value ? t('telephony.supervision.total', { total: supervision.data.value.total }) : t('telephony.supervision.totalUnknown')"
          :page="queuePage"
          :pages="queuePages"
          :disabled="!hydrated || supervision.isFetching.value"
          @update:page="queuePage = $event"
        />
      </template>
    </TelephonyQueueOverview>

    <SharedListCard>
      <SharedDataTable
        bare
        :rows="items"
        :columns="columns"
        :row-key="row => row.extension.id"
        :loading="agents.isLoading.value"
        :error="agents.data.value ? undefined : agents.error.value ?? undefined"
        empty-icon="i-lucide-headset"
        :empty-text="t('telephony.agent.empty')"
        :caption="t('telephony.agent.title')"
        data-testid="agents-table"
        @retry="agents.refetch()"
      >
        <template #name-cell="{ row }">
          <span class="block truncate font-medium text-highlighted"><bdi>{{ agentName(row.original) }}</bdi></span>
        </template>
        <template #extension-cell="{ row }">
          <bdi dir="ltr" class="tabular-nums">{{ row.original.extension.number }}</bdi>
        </template>
        <template #queues-cell="{ row }">
          <span v-if="row.original.queues.length">{{ row.original.queues.map(queue => queue.name).join('، ') }}</span>
          <template v-else><span aria-hidden="true" class="text-muted">—</span><span class="sr-only">{{ t('states.noValue') }}</span></template>
        </template>
        <template #status-cell="{ row }">
          <div class="grid gap-1">
            <USelect
              :model-value="agentStatusValue(row.original)"
              :items="statusItems(row.original)"
              :loading="savingId === row.original.extension.id"
              :disabled="locked"
              :aria-label="t('telephony.agent.statusOf', { name: agentName(row.original) })"
              class="w-full"
              :data-testid="`agent-status-${row.original.extension.id}`"
              @update:model-value="value => setStatus(row.original, String(value))"
            />
            <span v-if="row.original.autoReason" class="text-xs text-warning">{{ t('telephony.agent.autoMissedCalls') }}</span>
          </div>
        </template>
        <template #device-cell="{ row }">
          <SharedStatusBadge size="sm" :tone="deviceTone(row.original)" :label="t(deviceKey(row.original))" />
        </template>
        <template #changedAt-cell="{ row }">
          <bdi dir="ltr" class="tabular-nums">{{ changedAt(row.original) }}</bdi>
        </template>
        <template #mobile-row="{ row }">
          <div class="grid min-w-0 gap-2">
            <div class="flex min-w-0 items-center justify-between gap-2">
              <span class="flex min-w-0 items-center gap-2">
                <bdi class="min-w-0 truncate font-semibold text-highlighted">{{ agentName(row) }}</bdi>
                <bdi dir="ltr" class="text-sm tabular-nums text-muted">{{ row.extension.number }}</bdi>
              </span>
              <SharedStatusBadge size="sm" :tone="AGENT_STATUS_TONE[row.status]" :label="t(`telephony.agent.status.${row.status}`)" class="shrink-0" />
            </div>
            <USelect
              :model-value="agentStatusValue(row)"
              :items="statusItems(row)"
              :loading="savingId === row.extension.id"
              :disabled="locked"
              :aria-label="t('telephony.agent.statusOf', { name: agentName(row) })"
              class="w-full"
              @update:model-value="value => setStatus(row, String(value))"
            />
            <p class="flex flex-wrap gap-x-3 gap-y-1 text-sm text-muted">
              <span>{{ t(deviceKey(row)) }}</span>
              <span v-if="row.queues.length">{{ row.queues.map(queue => queue.name).join('، ') }}</span>
              <span v-if="row.autoReason" class="text-warning">{{ t('telephony.agent.autoMissedCalls') }}</span>
            </p>
          </div>
        </template>
      </SharedDataTable>
    </SharedListCard>
  </SharedListPage>
</template>
