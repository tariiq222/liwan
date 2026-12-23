<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import { useQuery } from '@tanstack/vue-query'
import type { TelephonyCall } from '@liwan/contracts'
import { TelephonyCallDirectionSchema, TelephonyCallListSchema, TelephonyCallStateSchema, TelephonyRecordingStateSchema, TelephonyLineListSchema } from '@liwan/contracts'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { CALL_STATE_TONE, callDuration, callNumber, callParty, callTime, callWait, recordingAvailable } from '@/components/telephony/callPresentation'
import { TELEPHONY_LINES_KEY } from '@/composables/telephony/linePresentation'
import { TELEPHONY_QUEUES_FEATURE, useTelephonyQueuesQuery } from '@/composables/telephony/queuePresentation'
import { hasFeature } from '@/modules/registry'
import { firstQuery, lastPageOffset, parseOffset } from '@/utils/routeQuery'

/**
 * The call log: each call with its number and the customer it belongs to, the line it came through, the employee who
 * took it, when it started and how long it lasted; a tenant with the queues feature also sees the queue, the wait and
 * whether the caller gave up. The filters and the page live in the URL, and every row opens its call with this exact
 * address, so the call's back link returns to the same filters and page.
 */
const PAGE_SIZE = 25
const ALL = 'all'
const DIRECTIONS = TelephonyCallDirectionSchema.options
const STATES = TelephonyCallStateSchema.options

const { t } = useI18n()
const { $api } = useApi()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const { me } = useMe()
const { canView } = useAccess()
const recordingAllowed = computed(() => canView('telephony.recordings.listen') && hasFeature(me.value, 'telephony.recording'))
const recordingState = computed(() => recordingAllowed.value ? routeChoice(TelephonyRecordingStateSchema.options, route.query.recordingState) : undefined)
const from = computed(() => firstQuery(route.query.from) || undefined)
const to = computed(() => firstQuery(route.query.to) || undefined)

/** The choice the URL names when the contract knows it; anything else reads as no filter. */
function routeChoice<T extends string>(choices: readonly T[], value: unknown): T | undefined {
  const raw = firstQuery(value)
  return choices.find(choice => choice === raw)
}
const direction = computed(() => routeChoice(DIRECTIONS, route.query.direction))
const state = computed(() => routeChoice(STATES, route.query.state))
/** A record id the URL names; anything that is not a positive integer reads as no filter. */
function routeId(value: unknown): number | undefined {
  const id = Number(firstQuery(value))
  return Number.isSafeInteger(id) && id > 0 ? id : undefined
}
const queuesEnabled = computed(() => hasFeature(me.value, TELEPHONY_QUEUES_FEATURE))
const lineId = computed(() => routeId(route.query.lineId))
const queueId = computed(() => (queuesEnabled.value ? routeId(route.query.queueId) : undefined))
const abandoned = computed(() => (queuesEnabled.value && firstQuery(route.query.abandoned) === 'true' ? true : undefined))
// An offset that falls between two pages lands on the page it is in.
const offset = computed(() => Math.floor(parseOffset(route.query.offset) / PAGE_SIZE) * PAGE_SIZE)
const timeZone = computed(() => me.value?.tz)

const calls = useQuery({
  queryKey: ['telephony', 'calls', direction, state, lineId, queueId, abandoned, recordingState, from, to, offset],
  queryFn: ({ signal }) => $api('/api/v1/telephony/calls', {
    query: {
      recordingState: recordingState.value,
      from: from.value,
      to: to.value,
      direction: direction.value,
      state: state.value,
      lineId: lineId.value,
      queueId: queueId.value,
      abandoned: abandoned.value,
      limit: PAGE_SIZE,
      offset: offset.value,
    },
    schema: TelephonyCallListSchema,
    signal,
  }),
})

const lines = useQuery({
  queryKey: TELEPHONY_LINES_KEY,
  queryFn: ({ signal }) => $api('/api/v1/telephony/lines', { schema: TelephonyLineListSchema, signal }),
})
const queues = useTelephonyQueuesQuery(queuesEnabled)

const items = computed(() => calls.data.value?.items ?? [])
const total = computed(() => calls.data.value?.total ?? 0)
const page = computed(() => offset.value / PAGE_SIZE + 1)
const pages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const activeFilterCount = computed(() => [direction.value, state.value, lineId.value, queueId.value, abandoned.value, recordingState.value, from.value, to.value].filter(Boolean).length)

const recordingItems = computed(() => [{ value: ALL, label: t('telephony.calls.allRecordings') }, ...TelephonyRecordingStateSchema.options.map(value => ({ value, label: t(`telephony.recordingState.${value}`) }))])

const directionItems = computed(() => [{ value: ALL, label: t('telephony.filter.all') }, ...DIRECTIONS.map(value => ({ value, label: t(`telephony.direction.${value}`) }))])
const stateItems = computed(() => [{ value: ALL, label: t('telephony.filter.allStates') }, ...STATES.map(value => ({ value, label: t(`telephony.state.${value}`) }))])
const named = (records: readonly { id: number; name: string }[]) => records.map(record => ({ value: String(record.id), label: record.name }))
const lineItems = computed(() => [{ value: ALL, label: t('telephony.calls.allLines') }, ...named(lines.data.value?.items ?? [])])
const queueItems = computed(() => [{ value: ALL, label: t('telephony.calls.allQueues') }, ...named(queues.data.value?.items ?? [])])
const abandonedItems = computed(() => [{ value: ALL, label: t('telephony.calls.allCalls') }, { value: 'true', label: t('telephony.calls.abandonedOnly') }])

function writeQuery(patch: Record<string, string | null | undefined>) {
  void router.replace({ query: { ...route.query, ...patch } })
}
function setFilter(key: 'direction' | 'state' | 'lineId' | 'queueId' | 'abandoned' | 'recordingState', value: string) {
  if (!hydrated.value) return
  writeQuery({ [key]: value === ALL ? undefined : value, offset: undefined })
}
function setDate(key: 'from' | 'to', value: string | null) {
  if (!hydrated.value) return
  writeQuery({ [key]: value || undefined, offset: undefined })
}
function clearFilters() {
  if (!hydrated.value) return
  writeQuery({ direction: undefined, state: undefined, lineId: undefined, queueId: undefined, abandoned: undefined, recordingState: undefined, from: undefined, to: undefined, offset: undefined })
}
function setPage(next: number) {
  if (!hydrated.value || calls.isFetching.value || next < 1 || next > pages.value) return
  writeQuery({ offset: next > 1 ? String((next - 1) * PAGE_SIZE) : undefined })
}

// A kept link can point past the last page once calls are gone: it lands on the last page that still has rows.
watch([total, offset, () => calls.data.value, () => calls.isFetching.value], () => {
  if (!calls.data.value || calls.isFetching.value) return
  if (total.value === 0 || offset.value === 0 || items.value.length > 0) return
  const last = lastPageOffset(total.value, PAGE_SIZE)
  writeQuery({ offset: last > 0 ? String(last) : undefined })
})

const callTo = (id: number) => ({ path: `/calls/${id}`, query: returnToQuery(route.fullPath) })

const columns = computed<TableColumn<TelephonyCall>[]>(() => [
  { id: 'id', header: () => recordNumberHeader(t), meta: { class: { th: 'w-16 text-start', td: 'w-16 whitespace-nowrap' } } },
  { accessorKey: 'startedAt', header: t('telephony.column.started'), meta: { class: { th: 'w-44 text-start', td: 'w-44 whitespace-nowrap' } } },
  { accessorKey: 'direction', header: t('telephony.column.direction'), meta: { class: { th: 'w-28 text-start', td: 'w-28 whitespace-nowrap' } } },
  { accessorKey: 'remoteNumber', header: t('telephony.column.number'), meta: { title: true, class: { th: 'min-w-48 text-start', td: 'max-w-0' } } },
  { accessorKey: 'line', header: t('telephony.calls.line'), meta: { class: { th: 'text-start', td: 'whitespace-nowrap' } } },
  ...(queuesEnabled.value
    ? [
        { accessorKey: 'queue', header: t('telephony.calls.queue'), meta: { class: { th: 'text-start', td: 'whitespace-nowrap' } } },
        { accessorKey: 'waitSeconds', header: t('telephony.calls.waitTime'), meta: { class: { th: 'w-24 text-end', td: 'w-24 whitespace-nowrap text-end' } } },
      ]
    : []),
  { accessorKey: 'user', header: t('telephony.column.user'), meta: { class: { th: 'text-start', td: 'whitespace-nowrap' } } },
  { accessorKey: 'state', header: t('telephony.column.state'), meta: { class: { th: 'w-32 text-start', td: 'w-32 whitespace-nowrap' } } },
  ...(recordingAllowed.value ? [{ accessorKey: 'recordingState', header: t('telephony.calls.recording'), meta: { class: { th: 'text-start', td: 'whitespace-nowrap' } } }] : []),
  { accessorKey: 'durationSeconds', header: t('telephony.column.duration'), meta: { class: { th: 'w-24 text-end', td: 'w-24 whitespace-nowrap text-end' } } },
])
</script>

<template>
  <SharedListPage :title="t('telephony.title')" :description="t('telephony.calls.description')">
    <template #actions>
      <UButton :to="{ path: '/calls/routing', query: returnToQuery(route.fullPath) }" color="neutral" variant="outline" icon="i-lucide-phone-forwarded" :label="t('telephony.routing.title')" data-testid="calls-routing" />
    </template>
    <SharedListCard>
      <template #filters>
        <SharedFilterBar embedded class="w-full" :active-count="activeFilterCount" :disabled="!hydrated" @clear="clearFilters">
          <SharedFilterField :label="t('telephony.reports.from')" for="calls-from">
            <SharedDateField id="calls-from" :model-value="from ?? null" :max-value="to ?? null" :disabled="!hydrated" @update:model-value="setDate('from', $event)" />
          </SharedFilterField>
          <SharedFilterField :label="t('telephony.reports.to')" for="calls-to">
            <SharedDateField id="calls-to" :model-value="to ?? null" :min-value="from ?? null" :disabled="!hydrated" @update:model-value="setDate('to', $event)" />
          </SharedFilterField>
          <USelect v-if="recordingAllowed" :model-value="recordingState ?? ALL" :items="recordingItems" class="w-full md:w-48" :aria-label="t('telephony.calls.recording')" :disabled="!hydrated" @update:model-value="value => setFilter('recordingState', String(value))" />
          <USelect
            :model-value="direction ?? ALL"
            :items="directionItems"
            icon="i-lucide-arrow-left-right"
            class="w-full md:w-48"
            :aria-label="t('telephony.column.direction')"
            :disabled="!hydrated"
            data-testid="calls-direction"
            @update:model-value="value => setFilter('direction', String(value))"
          />
          <USelect
            :model-value="state ?? ALL"
            :items="stateItems"
            icon="i-lucide-activity"
            class="w-full md:w-44"
            :aria-label="t('telephony.column.state')"
            :disabled="!hydrated"
            data-testid="calls-state"
            @update:model-value="value => setFilter('state', String(value))"
          />
          <USelect
            :model-value="lineId ? String(lineId) : ALL"
            :items="lineItems"
            icon="i-lucide-cable"
            class="w-full md:w-44"
            :aria-label="t('telephony.calls.line')"
            :disabled="!hydrated"
            data-testid="calls-line"
            @update:model-value="value => setFilter('lineId', String(value))"
          />
          <template v-if="queuesEnabled">
            <USelect
              :model-value="queueId ? String(queueId) : ALL"
              :items="queueItems"
              icon="i-lucide-users"
              class="w-full md:w-44"
              :aria-label="t('telephony.calls.queue')"
              :disabled="!hydrated"
              data-testid="calls-queue"
              @update:model-value="value => setFilter('queueId', String(value))"
            />
            <USelect
              :model-value="abandoned ? 'true' : ALL"
              :items="abandonedItems"
              icon="i-lucide-phone-missed"
              class="w-full md:w-52"
              :aria-label="t('telephony.calls.abandoned')"
              :disabled="!hydrated"
              data-testid="calls-abandoned"
              @update:model-value="value => setFilter('abandoned', String(value))"
            />
          </template>
        </SharedFilterBar>
      </template>

      <SharedDataTable
        bare
        :rows="items"
        :columns="columns"
        row-key="id"
        :row-to="row => callTo(row.id)"
        :loading="calls.isLoading.value"
        :error="calls.error.value"
        :empty-icon="activeFilterCount ? 'i-lucide-filter-x' : 'i-lucide-phone'"
        :empty-text="t(activeFilterCount ? 'app.noResults' : 'telephony.calls.empty')"
        :caption="t('telephony.title')"
        data-testid="calls-table"
        @retry="calls.refetch()"
      >
        <template #id-cell="{ row }">
          <SharedRecordNumber :value="row.original.id" />
        </template>
        <template #startedAt-cell="{ row }">
          <bdi v-if="callTime(row.original.startedAt, timeZone)" dir="ltr" class="tabular-nums">{{ callTime(row.original.startedAt, timeZone) }}</bdi>
          <template v-else><span aria-hidden="true" class="text-muted">—</span><span class="sr-only">{{ t('states.noValue') }}</span></template>
        </template>
        <template #direction-cell="{ row }">
          {{ t(`telephony.direction.${row.original.direction}`) }}
        </template>
        <template #remoteNumber-cell="{ row }">
          <NuxtLink :to="callTo(row.original.id)" class="block min-w-0 rounded-inner focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary">
            <template v-if="row.original.partner">
              <bdi class="block truncate font-medium text-highlighted">{{ row.original.partner.name }}</bdi>
              <bdi dir="ltr" class="block truncate text-muted tabular-nums">{{ callNumber(row.original) }}</bdi>
            </template>
            <bdi v-else-if="callNumber(row.original)" dir="ltr" class="block truncate font-medium tabular-nums">{{ callNumber(row.original) }}</bdi>
            <template v-else><span aria-hidden="true" class="text-muted">—</span><span class="sr-only">{{ t('states.noValue') }}</span></template>
          </NuxtLink>
        </template>
        <template #line-cell="{ row }">
          <bdi v-if="row.original.line">{{ row.original.line.name }}</bdi>
          <template v-else><span aria-hidden="true" class="text-muted">—</span><span class="sr-only">{{ t('states.noValue') }}</span></template>
        </template>
        <template #queue-cell="{ row }">
          <bdi v-if="row.original.queue">{{ row.original.queue.name }}</bdi>
          <template v-else><span aria-hidden="true" class="text-muted">—</span><span class="sr-only">{{ t('states.noValue') }}</span></template>
        </template>
        <template #waitSeconds-cell="{ row }">
          <bdi v-if="callWait(row.original.waitSeconds)" dir="ltr" class="tabular-nums">{{ callWait(row.original.waitSeconds) }}</bdi>
          <template v-else><span aria-hidden="true" class="text-muted">—</span><span class="sr-only">{{ t('states.noValue') }}</span></template>
        </template>
        <template #user-cell="{ row }">
          <bdi v-if="row.original.user">{{ row.original.user.name }}</bdi>
          <template v-else><span aria-hidden="true" class="text-muted">—</span><span class="sr-only">{{ t('states.noValue') }}</span></template>
        </template>
        <template #state-cell="{ row }">
          <span class="inline-flex flex-wrap items-center gap-1">
            <SharedStatusBadge size="sm" :tone="CALL_STATE_TONE[row.original.state]" :label="t(`telephony.state.${row.original.state}`)" />
            <SharedStatusBadge v-if="row.original.abandoned" size="sm" tone="warning" :label="t('telephony.calls.abandoned')" />
          </span>
        </template>
        <template #recordingState-cell="{ row }">
          <NuxtLink v-if="recordingAvailable(row.original)" :to="callTo(row.original.id)" class="font-medium text-primary hover:underline">{{ t('telephony.calls.reviewRecording') }}</NuxtLink>
          <span v-else class="text-muted">{{ t(`telephony.recordingState.${row.original.recordingState}`) }}</span>
        </template>
        <template #durationSeconds-cell="{ row }">
          <bdi v-if="callDuration(row.original.durationSeconds)" dir="ltr" class="tabular-nums">{{ callDuration(row.original.durationSeconds) }}</bdi>
          <template v-else><span aria-hidden="true" class="text-muted">—</span><span class="sr-only">{{ t('states.noValue') }}</span></template>
        </template>
        <template #mobile-row="{ row }">
          <NuxtLink :to="callTo(row.id)" class="grid min-w-0 gap-1.5 focus-visible:outline-none">
            <div class="flex min-w-0 items-center justify-between gap-2">
              <span class="flex min-w-0 items-center gap-2">
                <SharedRecordNumber :value="row.id" />
                <bdi :dir="row.partner ? 'auto' : 'ltr'" class="min-w-0 truncate font-semibold text-highlighted tabular-nums">{{ callParty(row) || t('states.noValue') }}</bdi>
              </span>
              <span class="flex shrink-0 items-center gap-1">
                <SharedStatusBadge v-if="row.abandoned" size="sm" tone="warning" :label="t('telephony.calls.abandoned')" />
                <SharedStatusBadge size="sm" :tone="CALL_STATE_TONE[row.state]" :label="t(`telephony.state.${row.state}`)" />
              </span>
            </div>
            <span v-if="recordingAllowed" class="text-sm text-muted">{{ t(recordingAvailable(row) ? 'telephony.calls.reviewRecording' : `telephony.recordingState.${row.recordingState}`) }}</span>
            <div class="flex min-w-0 flex-wrap items-center justify-between gap-x-3 gap-y-1 text-sm text-muted">
              <span class="min-w-0 flex-1">
                {{ t(`telephony.direction.${row.direction}`) }}
                <template v-if="row.user"> · {{ row.user.name }}</template>
                <template v-if="row.line"> · {{ row.line.name }}</template>
                <template v-if="row.queue"> · {{ row.queue.name }}</template>
                <template v-if="callWait(row.waitSeconds)"> · {{ t('telephony.calls.waitTime') }} <bdi dir="ltr" class="tabular-nums">{{ callWait(row.waitSeconds) }}</bdi></template>
                <template v-if="callTime(row.startedAt, timeZone)"> · <bdi dir="ltr" class="whitespace-nowrap tabular-nums">{{ callTime(row.startedAt, timeZone) }}</bdi></template>
              </span>
              <bdi v-if="callDuration(row.durationSeconds)" dir="ltr" class="shrink-0 font-medium tabular-nums text-default">{{ callDuration(row.durationSeconds) }}</bdi>
            </div>
          </NuxtLink>
        </template>
      </SharedDataTable>

      <template v-if="!calls.error.value && items.length" #footer>
        <SharedListFooter
          :count-label="t('telephony.calls.count', { shown: items.length, total }, total)"
          count-test-id="calls-count"
          :page="page"
          :pages="pages"
          :disabled="!hydrated || calls.isFetching.value"
          @update:page="setPage"
        />
      </template>
    </SharedListCard>
  </SharedListPage>
</template>
