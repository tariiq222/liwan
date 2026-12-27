<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { MeetingListItem } from '@liwan/contracts'
import { refDebounced } from '@vueuse/core'
import FilterBar from '@liwan/ui/app/components/shared/data/FilterBar.vue'
import RecordNumber from '@liwan/ui/app/components/shared/data/RecordNumber.vue'
import MeetingProjectFilter from '@/components/meetings/MeetingProjectFilter.vue'
import { formatCalendarDate, formatLiwanTime } from '@liwan/ui/app/composables/calendarDate'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { useMeetingListQuerySync } from '@/composables/useMeetingListQuerySync'
import { usePeople } from '@/composables/usePeople'
import { useMeetings } from '@/composables/useMeetings'
import { useMeetingListKpis } from '@/composables/useMeetingKpis'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { formatLocalDateTime } from '@/utils/meetingDateTime'
import { meetingStateBadgeProps } from '@/utils/meetingStatus'
import { clearMeetingListFilters, meetingDateRange, meetingViewOptions, meetingViewQuery, parseMeetingListFilters, patchMeetingListQuery, type MeetingFilterKey, type MeetingFilterPatch } from '@/utils/meetingListFilters'
import { parseOffset } from '@/utils/routeQuery'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const hydrated = useHydrated()
const { shown: kpisShown } = useKpiVisibility()
const { can } = useAccess()
const hasProjectFilter = useRecordPickerAvailable('project')
const routeFilters = computed(() => parseMeetingListFilters(route.query))
const search = ref(routeFilters.value.q)
const state = ref(routeFilters.value.state)
const mine = ref(routeFilters.value.mine)
const organizerSearch = ref('')
const dateFrom = ref(routeFilters.value.dateFrom)
const dateTo = ref(routeFilters.value.dateTo)
const dateFromField = computed({ get: () => dateFrom.value || null, set: value => { dateFrom.value = value || '' } })
const dateToField = computed({ get: () => dateTo.value || null, set: value => { dateTo.value = value || '' } })
const debouncedSearch = refDebounced(search, 250)
const debouncedOrganizerSearch = refDebounced(organizerSearch, 250)
const organizerQuery = usePeople(debouncedOrganizerSearch)

const listPath = '/meetings'
const limit = 25
const offset = ref(parseOffset(route.query.offset))
const { isCurrentList, currentListQuery, liveListQuery, liveReturnTo, replaceListQuery, isPlainClick } = useMeetingListQuerySync({
  router,
  route,
  listPath,
  search,
  debouncedSearch,
  offset,
  livePatch: current => {
    const patch: MeetingFilterPatch = {}
    if (state.value !== current.state) patch.state = state.value || undefined
    if (mine.value !== current.mine) patch.mine = mine.value
    if (dateFrom.value !== current.dateFrom) patch.date_from = dateFrom.value || undefined
    if (dateTo.value !== current.dateTo) patch.date_to = dateTo.value || undefined
    return patch
  },
  syncFromRoute: to => {
    const next = parseMeetingListFilters(to.query)
    state.value = next.state
    mine.value = next.mine
    dateFrom.value = next.dateFrom
    dateTo.value = next.dateTo
  },
  onNavigationStart: handler => useNuxtApp().hook('liwan:navigation:start', handler),
})
function openRecord(event: MouseEvent, record: { id: number }) {
  if (!hydrated.value || !isCurrentList() || !isPlainClick(event)) return
  event.preventDefault()
  void router.push(meetingTo(record)).catch(() => undefined)
}
function openCreate(event: MouseEvent) {
  if (!can('meetings.create') || !hydrated.value || !isCurrentList() || !isPlainClick(event)) return
  if (!(event.target as Element | null)?.closest('[data-testid="meeting-new"]')) return
  event.preventDefault()
  void router.push({ path: `${listPath}/new`, query: returnToQuery(liveReturnTo()) }).catch(() => undefined)
}

const validStates = ['draft', 'confirmed', 'done', 'cancelled']
const ALL_STATES = '__all__'
const stateSelect = computed({
  get: () => state.value || ALL_STATES,
  set: value => { state.value = value === ALL_STATES ? '' : String(value) },
})
const stateOptions = computed(() => [
  { value: ALL_STATES, label: t('meetingsUi.allStates') },
  ...validStates.map(code => ({ value: code, label: t(`meetingsUi.state.${code}`) })),
])
const dateValidation = computed(() => meetingDateRange(dateFrom.value, dateTo.value))
const query = useMeetings(computed(() => ({
  q: debouncedSearch.value.trim() || undefined,
  state: validStates.includes(routeFilters.value.state) ? routeFilters.value.state : undefined,
  mine: routeFilters.value.mine || undefined,
  project_id: routeFilters.value.projectId,
  organizer_id: routeFilters.value.organizerId,
  date_from: !dateValidation.value.invalid && !dateValidation.value.reversed && dateValidation.value.fromValid ? routeFilters.value.dateFrom || undefined : undefined,
  date_to: !dateValidation.value.invalid && !dateValidation.value.reversed && dateValidation.value.toValid ? routeFilters.value.dateTo || undefined : undefined,
  series_id: routeFilters.value.seriesId,
  limit,
  offset: offset.value,
})))
// The tiles count under the scope filters only; each tile brings its own state and dates.
const kpis = useMeetingListKpis(() => ({
  q: debouncedSearch.value.trim() || undefined,
  mine: routeFilters.value.mine || undefined,
  project_id: routeFilters.value.projectId,
  organizer_id: routeFilters.value.organizerId,
  series_id: routeFilters.value.seriesId,
}), kpisShown)
const nextUpcoming = computed(() => kpis.nextUpcoming?.value ?? null)
const todayIso = computed(() => hydrated.value ? localIsoDay(new Date()) : '')
const rows = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
// The list's total as a tag in the heading, once the first page has arrived.
const countTags = computed(() => query.data.value ? [{ label: t('meetingsUi.countTag', { count: total.value }, total.value), kind: 'count' as const }] : [])
const page = computed(() => Math.floor(offset.value / limit) + 1)
const pages = computed(() => Math.max(1, Math.ceil(total.value / limit)))
const projectId = computed(() => routeFilters.value.projectId)
const seriesId = computed(() => routeFilters.value.seriesId)
const projectName = ref('')
const rememberedOrganizers = ref<Record<number, string>>({})
watch(() => organizerQuery.data.value, people => {
  if (!people?.length) return
  const next = { ...rememberedOrganizers.value }
  for (const person of people) next[person.user_id] = person.name
  rememberedOrganizers.value = next
}, { immediate: true })
const organizerOptions = computed(() => {
  const people = (organizerQuery.data.value ?? []).map(person => ({ id: person.user_id, name: person.name }))
  const selected = routeFilters.value.organizerId
  if (selected && !people.some(person => person.id === selected)) people.unshift({ id: selected, name: rememberedOrganizers.value[selected] ?? t('meetingsFilters.selectedOrganizer') })
  return people
})
// "All organizers" is not a match for a typed search, so a search nobody matches leaves the menu empty and says so.
const organizerItems = computed(() => [
  ...(organizerSearch.value.trim() ? [] : [{ label: t('meetingsFilters.allOrganizers'), value: 'all' }]),
  ...organizerOptions.value.map(person => ({ label: person.name, value: String(person.id) })),
])
const selectedOrganizerLabel = computed(() => organizerOptions.value.find(person => person.id === routeFilters.value.organizerId)?.name ?? t('meetingsFilters.selectedOrganizer'))
const selectedState = computed(() => validStates.includes(routeFilters.value.state) ? routeFilters.value.state : '')
const activeFilterCount = computed(() => [
  search.value.trim(),
  selectedState.value,
  routeFilters.value.mine ? 'mine' : '',
  projectId.value,
  routeFilters.value.organizerId,
  routeFilters.value.dateFrom,
  routeFilters.value.dateTo,
  seriesId.value,
].filter(Boolean).length)
const invalidDateRange = computed(() => dateValidation.value.invalid || dateValidation.value.reversed)

function localTime(value: string | null) {
  if (!value) return ''
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return formatLocalDateTime(value)
  return hydrated.value ? formatLiwanTime(parsed) : ''
}

function meetingRecordNumber(meeting: { reference: string; id: number }) {
  return meeting.reference.trim() || meeting.id
}

// Reading order: the title (the strongest text) with its muted reference below, then date, organizer, state and resolutions.
const columns = computed<TableColumn<MeetingListItem>[]>(() => [
  { accessorKey: 'name', header: t('meetingsUi.title'), meta: { title: true, class: { th: 'min-w-64 w-[38%]', td: 'max-w-0' } } },
  { accessorKey: 'meeting_date', header: t('meetingsUi.date'), meta: { class: { th: 'w-40', td: 'w-40 whitespace-nowrap' } } },
  { accessorKey: 'organizer', header: t('meetingsUi.organizer'), meta: { class: { th: 'w-44', td: 'w-44 max-w-0' } } },
  { accessorKey: 'state', header: t('meetingsUi.stateLabel'), meta: { class: { th: 'w-32', td: 'w-32 whitespace-nowrap' } } },
  { accessorKey: 'open_resolution_count', header: t('meetingsUi.resolutions'), meta: { class: { th: 'w-28', td: 'w-28 whitespace-nowrap' } } },
])

function meetingTo(meeting: { id: number }) {
  return { path: `/meetings/${meeting.id}`, query: returnToQuery(liveReturnTo()) }
}

const createTo = computed(() => ({ path: '/meetings/new', query: returnToQuery(liveReturnTo()) }))

watch(() => route.query.state, value => {
  const next = typeof value === 'string' ? value : ''
  if (next !== state.value) state.value = next
})
watch(() => route.query.mine, value => {
  const next = value === '1' || value === 'true'
  if (next !== mine.value) mine.value = next
})
watch(() => route.query.date_from, value => {
  const next = typeof value === 'string' ? value : ''
  if (next !== dateFrom.value) dateFrom.value = next
})
watch(() => route.query.date_to, value => {
  const next = typeof value === 'string' ? value : ''
  if (next !== dateTo.value) dateTo.value = next
})
watch([dateFrom, dateTo], ([from, to]) => {
  const current = parseMeetingListFilters(currentListQuery())
  if (from === current.dateFrom && to === current.dateTo) return
  void replaceListQuery(patchMeetingListQuery(liveListQuery(), {
    date_from: from || undefined,
    date_to: to || undefined,
  }))
})
function onStateChange(value: unknown) {
  stateSelect.value = String(value)
  applyFilters()
}
const scopeItems = computed(() => [
  { value: 'all', label: t('meetingsFilters.allMeetings') },
  { value: 'mine', label: t('meetingsUi.mine') },
])
function onScopeChange(value: unknown) {
  toggleMine(value === 'mine')
}
const viewOptions = computed(() => meetingViewOptions(t))
function onViewChange(value: string) {
  if (value !== 'calendar' || !hydrated.value || !isCurrentList()) return
  void router.push({ path: '/meetings/calendar', query: meetingViewQuery(parseMeetingListFilters(liveListQuery())) })
}
function toggleMine(value: boolean) {
  mine.value = value
  applyFilters()
}
function applyFilters() {
  void replaceListQuery(patchMeetingListQuery(liveListQuery(), {
    state: state.value || undefined,
    mine: mine.value,
    organizer_id: routeFilters.value.organizerId,
    date_from: dateFrom.value || undefined,
    date_to: dateTo.value || undefined,
  }))
}

function clearFilters() {
  search.value = ''
  state.value = ''
  mine.value = false
  organizerSearch.value = ''
  dateFrom.value = ''
  dateTo.value = ''
  void replaceListQuery(clearMeetingListFilters(liveListQuery()))
}
function clearFilter(key: MeetingFilterKey) {
  if (key === 'q') search.value = ''
  if (key === 'state') state.value = ''
  if (key === 'mine') mine.value = false
  if (key === 'date_from') dateFrom.value = ''
  if (key === 'date_to') dateTo.value = ''
  const patch = (key === 'mine' ? { mine: false } : { [key]: undefined }) as MeetingFilterPatch
  void replaceListQuery(patchMeetingListQuery(liveListQuery(), patch))
}
function setProject(value: number | undefined) {
  void replaceListQuery(patchMeetingListQuery(liveListQuery(), { project_id: value }))
}
function setOrganizer(value: unknown) {
  const selected = String(value)
  void replaceListQuery(patchMeetingListQuery(liveListQuery(), { organizer_id: selected ? Number(selected) : undefined }))
}
function setPage(next: number) {
  if (!hydrated.value || query.isFetching.value || next < 1 || next > pages.value) return
  offset.value = (next - 1) * limit
  void replaceListQuery(patchMeetingListQuery(liveListQuery(), { offset: offset.value || undefined }))
}
</script>

<template>
  <SharedListPage
    :title="t('nav.meetings')"
    :tags="countTags"
    :create-to="can('meetings.create') ? createTo : undefined"
    :create-label="t('nav.newMeeting')"
    create-test-id="meeting-new"
    @click.capture="openCreate"
  >
    <template #kpis>
      <SharedKpiStrip v-if="hydrated" :tiles="kpis.tiles.value" :loading="kpis.loading.value" :label="t('meetingsKpi.label')" data-testid="meeting-kpi-strip" />
    </template>
    <SharedRecordSection
      v-if="hydrated && nextUpcoming && !invalidDateRange && !query.error.value"
      variant="action"
      data-testid="meeting-next-up"
    >
      <div class="flex flex-wrap items-center justify-between gap-(--liwan-gap-card)">
        <div class="flex min-w-0 flex-1 items-center gap-(--liwan-gap-card)">
          <span class="hidden size-10 shrink-0 place-items-center rounded-control bg-primary/10 text-primary sm:grid" aria-hidden="true">
            <UIcon name="i-lucide-calendar-clock" class="size-5" />
          </span>
          <div class="grid min-w-0 gap-1">
            <div class="flex min-w-0 flex-wrap items-center gap-2">
              <SharedStatusBadge tone="info" :label="t('meetingsUi.nextUp')" size="sm" class="shrink-0" />
              <NuxtLink
                :to="meetingTo(nextUpcoming)"
                @click.capture="openRecord($event, nextUpcoming)"
                class="min-w-0 truncate text-base font-bold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              >{{ nextUpcoming.name }}</NuxtLink>
              <RecordNumber :value="meetingRecordNumber(nextUpcoming)" class="shrink-0" />
            </div>
            <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
              <span v-if="nextUpcoming.meeting_date" class="inline-flex items-center gap-1 whitespace-nowrap">
                <UIcon name="i-lucide-calendar" class="size-3.5 shrink-0" aria-hidden="true" />
                <span>{{ formatCalendarDate(nextUpcoming.meeting_date) }}</span>
                <UBadge v-if="todayIso && nextUpcoming.meeting_date === todayIso" color="info" variant="subtle" size="xs">{{ t('meetingsUi.today') }}</UBadge>
              </span>
              <span v-if="nextUpcoming.start_datetime" class="inline-flex items-center gap-1 whitespace-nowrap">
                <UIcon name="i-lucide-clock" class="size-3.5 shrink-0" aria-hidden="true" />
                <span>{{ localTime(nextUpcoming.start_datetime) }}</span>
              </span>
              <span v-if="nextUpcoming.organizer" class="inline-flex min-w-0 items-center gap-1">
                <UIcon name="i-lucide-user" class="size-3.5 shrink-0" aria-hidden="true" />
                <span class="truncate">{{ nextUpcoming.organizer.name }}</span>
              </span>
            </div>
          </div>
        </div>
        <UButton
          size="sm"
          color="neutral"
          variant="outline"
          icon="i-lucide-file-text"
          :to="meetingTo(nextUpcoming)"
          :label="t('meetingsUi.openMeeting')"
          class="shrink-0 bg-default"
          @click.capture="openRecord($event, nextUpcoming)"
        />
      </div>
    </SharedRecordSection>
    <SharedListCard>
      <template #filters>
        <FilterBar embedded class="w-full" :active-count="activeFilterCount" :clear-label="t('meetingsUi.clear')" :disabled="!hydrated" @clear="clearFilters">
          <template #search>
            <UInput id="meeting-search" v-model="search" icon="i-lucide-search" class="w-full" :disabled="!hydrated" :placeholder="t('meetingsFilters.searchMeetings')" :aria-label="t('meetingsFilters.searchMeetings')">
              <template v-if="search" #trailing>
                <UButton type="button" color="neutral" variant="link" size="sm" icon="i-lucide-x" :aria-label="t('meetingsFilters.clearSearch')" class="-me-1" @click="clearFilter('q')" />
              </template>
            </UInput>
          </template>
          <template #default>
            <USelect data-testid="meeting-state" class="w-full md:w-36" icon="i-lucide-activity" :items="stateOptions" :model-value="stateSelect" :disabled="!hydrated" :aria-label="t('meetingsUi.stateLabel')" @update:model-value="onStateChange" />
            <MeetingProjectFilter v-if="hasProjectFilter" id="meeting-project" hide-label class="w-full md:w-36" :model-value="projectId" @update:model-value="setProject" @resolved-name="projectName = $event" />
            <USelectMenu
              id="meeting-organizer"
              v-model:search-term="organizerSearch"
              :ignore-filter="true"
              class="w-full min-w-0 md:w-40"
              icon="i-lucide-user"
              value-key="value"
              :model-value="routeFilters.organizerId ? String(routeFilters.organizerId) : 'all'"
              :items="organizerItems"
              :loading="organizerQuery.isLoading.value"
              :disabled="!hydrated"
              :aria-label="t('meetingsFilters.organizer')"
              @update:model-value="setOrganizer($event === 'all' ? '' : $event)"
            >
              <!-- Loading and failure answers stay in #content-bottom so they remain visible even while the default "all" option is present. -->
              <template v-if="organizerQuery.isLoading.value || organizerQuery.error.value" #content-bottom>
                <div class="border-t border-default px-2.5 py-2">
                  <span v-if="organizerQuery.isLoading.value" class="text-xs text-muted" role="status">{{ t('meetingsFilters.organizersLoading') }}</span>
                  <div v-else-if="organizerQuery.error.value" class="flex items-center justify-between gap-2 text-xs text-error" role="alert">
                    <span>{{ t('meetingsFilters.organizersError') }}</span>
                    <UButton type="button" color="neutral" variant="outline" size="xs" :disabled="!hydrated || organizerQuery.isLoading.value" :label="t('meetingsFilters.retry')" data-testid="meeting-organizer-retry" @click="organizerQuery.refetch()" />
                  </div>
                </div>
              </template>
              <template #empty>
                <span class="text-xs text-muted">{{ t('meetingsFilters.noOrganizers') }}</span>
              </template>
            </USelectMenu>
            <SharedDateField id="meeting-date-from" v-model="dateFromField" class="w-full md:w-40" :label="dateFromField ? undefined : t('meetingsFilters.fromDateLabel')" :aria-label="t('meetingsFilters.fromDateLabel')" :disabled="!hydrated" />
            <SharedDateField id="meeting-date-to" v-model="dateToField" class="w-full md:w-40" :label="dateToField ? undefined : t('meetingsFilters.toDateLabel')" :aria-label="t('meetingsFilters.toDateLabel')" :disabled="!hydrated" />
          </template>
          <template #scope>
            <SharedSegmentedControl data-testid="meeting-scope" :label="t('meetingsFilters.scope')" :items="scopeItems" :model-value="mine ? 'mine' : 'all'" :disabled="!hydrated" @update:model-value="onScopeChange" />
          </template>
          <template #view>
            <SharedViewSwitch data-testid="meeting-view-switch" model-value="list" :options="viewOptions" @update:model-value="onViewChange" />
          </template>
          <!-- The dropdowns show their own choice; only the series inherited from a link has no control, so it is the one chip. -->
          <template v-if="seriesId" #active>
            <SharedFilterChip :label="t('meetingsFilters.inheritedSeries')" @remove="clearFilter('series_id')" />
          </template>
        </FilterBar>
      </template>

      <UAlert v-if="invalidDateRange" class="m-(--liwan-card-pad-dense)" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="dateValidation.reversed ? t('meetingsFilters.reversedDates') : t('meetingsFilters.invalidDate')" />
      <SharedDataTable
        v-else
        bare
        density="comfortable"
        :rows="rows"
        :columns="columns"
        row-key="id"
        :row-to="meetingTo"
        :loading="query.isLoading.value"
        :error="query.error.value"
        :empty-text="t(activeFilterCount ? 'app.noResults' : 'meetingsUi.empty')"
        :caption="t('nav.meetings')"
        @retry="query.refetch()"
      >
        <template v-if="activeFilterCount || can('meetings.create')" #emptyAction>
          <UButton v-if="activeFilterCount" color="neutral" variant="outline" size="sm" :disabled="!hydrated" :label="t('meetingsUi.clear')" @click="clearFilters" />
          <UButton v-else-if="can('meetings.create')" icon="i-lucide-plus" size="sm" :disabled="!hydrated" :to="createTo" :label="t('nav.newMeeting')" />
        </template>
        <template #name-cell="{ row }">
          <NuxtLink
            :to="meetingTo(row.original)"
            @click.capture="openRecord($event, row.original)"
            data-testid="meeting-row"
            class="block min-w-0 truncate text-base font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
            >{{ row.original.name }}</NuxtLink>
          <div class="mt-0.5 flex min-w-0 items-center gap-1.5 text-xs text-muted">
            <RecordNumber :value="meetingRecordNumber(row.original)" />
          </div>
        </template>
        <template #meeting_date-cell="{ row }">
          <div class="grid gap-0.5 whitespace-nowrap">
            <div class="flex items-center gap-1.5">
              <span>{{ row.original.meeting_date ? formatCalendarDate(row.original.meeting_date) : '—' }}</span>
              <UBadge v-if="row.original.meeting_date === todayIso" color="info" variant="subtle" size="xs">{{ t('meetingsUi.today') }}</UBadge>
            </div>
            <span class="text-xs text-muted">{{ row.original.start_datetime ? localTime(row.original.start_datetime) : t('meetingsUx.timeUnavailable') }}</span>
          </div>
        </template>
        <template #organizer-cell="{ row }">
          <div v-if="row.original.organizer" class="flex min-w-0 items-center gap-2"><SharedPersonAvatar :people="[row.original.organizer]" /><span class="min-w-0 truncate text-muted">{{ row.original.organizer.name }}</span></div>
          <span v-else class="text-muted">—</span>
        </template>
        <template #state-cell="{ row }"><SharedStatusBadge v-bind="meetingStateBadgeProps(row.original.state, t)" data-testid="meeting-row-state" /></template>
        <template #open_resolution_count-cell="{ row }">
          <UBadge v-if="row.original.open_resolution_count > 0" color="warning" variant="subtle" size="xs">{{ t('meetingsUi.openCount', { count: row.original.open_resolution_count }, row.original.open_resolution_count) }}</UBadge>
          <span v-else class="text-muted">—</span>
        </template>
        <template #mobile-row="{ row }">
          <NuxtLink :to="meetingTo(row)" @click.capture="openRecord($event, row)" class="grid min-w-0 gap-2 focus-visible:outline-none">
            <div class="flex min-w-0 items-start justify-between gap-2">
              <span class="min-w-0 break-words font-semibold text-highlighted">{{ row.name }}</span>
              <SharedStatusBadge v-bind="meetingStateBadgeProps(row.state, t)" class="shrink-0" />
            </div>
            <div class="flex min-w-0 flex-wrap gap-x-3 gap-y-1 text-sm text-muted">
              <RecordNumber :value="meetingRecordNumber(row)" />
              <span>{{ row.meeting_date ? formatCalendarDate(row.meeting_date) : '—' }}</span>
              <span v-if="row.start_datetime">{{ localTime(row.start_datetime) }}</span>
              <span v-else>{{ t('meetingsUx.timeUnavailable') }}</span>
            </div>
          </NuxtLink>
        </template>
      </SharedDataTable>
      <template v-if="!invalidDateRange && !query.error.value && rows.length" #footer>
        <SharedListFooter :count-label="t('meetingsUi.footer.results', { shown: rows.length, total }, total)" count-test-id="meetings-result-count" :page="page" :pages="pages" :disabled="query.isFetching.value || !hydrated" @update:page="setPage" />
      </template>
    </SharedListCard>
  </SharedListPage>
</template>
