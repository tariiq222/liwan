<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { AppointmentBookingRow, AppointmentBookingState } from '@liwan/contracts'
import { formatCalendarDate } from '@liwan/ui/app/composables/calendarDate'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { kpiLink } from '@liwan/ui/app/utils/kpiLink'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { useAppointmentBookings } from '@/composables/appointments/useAppointments'
import { useAppointmentTypes } from '@/composables/appointments/useAppointmentTypes'
import { appointmentStateTone } from '@/utils/appointmentKpis'
import { bookingDateTime } from '@/utils/appointmentTime'
import { APPOINTMENT_PAGE_SIZE, APPOINTMENT_SEARCH_LIMIT, appointmentListQuery, paginateClientFilter } from '@/utils/appointmentList'
import { lastPageOffset, parseOffset } from '@/utils/routeQuery'

const props = defineProps<{ background?: boolean }>()

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const { can } = useAccess()
const hydrated = useHydrated()

const ALL = '__all__'
const PAGE_SIZE = APPOINTMENT_PAGE_SIZE

const day = computed(() => {
  const value = route.query.day
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : localIsoDay()
})
const today = computed(() => localIsoDay())
const state = computed<AppointmentBookingState | undefined>(() => {
  const value = route.query.state
  return value === 'pending' || value === 'scheduled' || value === 'confirmed' || value === 'canceled' ? value : undefined
})
const typeId = computed(() => {
  const value = Number(route.query.type_id)
  return Number.isSafeInteger(value) && value > 0 ? value : undefined
})
const searchQuery = computed(() => typeof route.query.q === 'string' ? route.query.q : '')
const needle = computed(() => searchQuery.value.trim().toLowerCase())
const searching = computed(() => needle.value.length > 0)
const offset = computed(() => parseOffset(route.query.offset))

const canRead = computed(() => hydrated.value && can('appointments.bookings.read'))
const types = useAppointmentTypes({}, canRead)
const bookings = useAppointmentBookings(() => ({
  from: day.value,
  to: day.value,
  ...(state.value ? { state: state.value } : {}),
  ...(typeId.value ? { type_id: typeId.value } : {}),
  limit: searching.value ? APPOINTMENT_SEARCH_LIMIT : PAGE_SIZE,
  offset: searching.value ? 0 : offset.value,
}), canRead)

const rawItems = computed(() => bookings.data.value?.items ?? [])
const total = computed(() => bookings.data.value?.total ?? 0)
const filteredItems = computed(() => {
  if (!searching.value) return rawItems.value
  return rawItems.value.filter(row =>
    row.requester_name.toLowerCase().includes(needle.value)
    || (row.reference?.toLowerCase().includes(needle.value) ?? false)
    || row.type_name.toLowerCase().includes(needle.value)
    || String(row.id).includes(needle.value),
  )
})
const clientPage = computed(() => paginateClientFilter(filteredItems.value, offset.value, PAGE_SIZE))
const items = computed(() => searching.value ? clientPage.value.items : rawItems.value)
const displayTotal = computed(() => searching.value ? clientPage.value.total : total.value)
const page = computed(() => searching.value ? clientPage.value.page : Math.floor(offset.value / PAGE_SIZE) + 1)
const pages = computed(() => searching.value ? clientPage.value.pages : Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const searchTruncated = computed(() => searching.value && total.value > APPOINTMENT_SEARCH_LIMIT)

const activeFilterCount = computed(() =>
  Number(Boolean(state.value)) + Number(Boolean(typeId.value)) + Number(Boolean(searchQuery.value.trim())),
)

const typeItems = computed(() => [
  { value: ALL, label: t('appointments.list.allTypes') },
  ...(types.data.value?.items ?? []).map(type => ({ value: String(type.id), label: type.name })),
])
const stateItems = computed(() => [
  { value: ALL, label: t('appointments.list.allStates') },
  ...(['pending', 'scheduled', 'confirmed', 'canceled'] as const).map(value => ({ value, label: t(`appointments.state.${value}`) })),
])

const columns = computed<TableColumn<AppointmentBookingRow>[]>(() => [
  { id: 'record', header: () => recordNumberHeader(t), meta: { class: { th: 'w-32 whitespace-nowrap px-2', td: 'w-32 whitespace-nowrap px-2' } } },
  { accessorKey: 'requester_name', header: t('appointments.list.requester'), meta: { title: true, class: { th: 'min-w-52 w-[34%]', td: 'max-w-0' } } },
  { accessorKey: 'type_name', header: t('appointments.list.type'), meta: { class: { th: 'w-44', td: 'w-44 max-w-0' } } },
  { accessorKey: 'start', header: t('appointments.list.time'), meta: { class: { th: 'w-48', td: 'w-48 whitespace-nowrap' } } },
  { accessorKey: 'state', header: t('appointments.list.state'), meta: { class: { th: 'w-36', td: 'w-36 whitespace-nowrap' } } },
])

function writeQuery(patch: Record<string, string | null | undefined>, resetOffset = true) {
  if (props.background) return
  void router.replace({ query: appointmentListQuery(route.query, patch, resetOffset) as Record<string, string | string[]> })
}

const step = (days: number) => {
  const date = new Date(`${day.value}T00:00:00`)
  date.setDate(date.getDate() + days)
  writeQuery({ day: localIsoDay(date) })
}

function clearFilters() {
  writeQuery({ q: undefined, state: undefined, type_id: undefined, offset: undefined })
}

function setPage(nextPage: number) {
  if (!hydrated.value || bookings.isFetching.value || nextPage < 1 || nextPage > pages.value) return
  const nextOffset = (nextPage - 1) * PAGE_SIZE
  writeQuery({ offset: nextOffset > 0 ? String(nextOffset) : undefined }, false)
}

watch([displayTotal, offset, () => bookings.data.value, () => bookings.isFetching.value], () => {
  if (props.background || !bookings.data.value || bookings.isFetching.value) return
  if (offset.value === 0 || items.value.length > 0) return
  const next = lastPageOffset(displayTotal.value, PAGE_SIZE)
  if (next === offset.value) return
  writeQuery({ offset: next > 0 ? String(next) : undefined }, false)
})

const listReturnTo = computed(() => kpiLink('/appointments', {
  day: typeof route.query.day === 'string' ? route.query.day : undefined,
  state: state.value,
  type_id: typeId.value,
  q: searchQuery.value.trim() || undefined,
  offset: offset.value || undefined,
}))

const createTo = computed(() => can('appointments.bookings.write')
  ? { path: '/appointments/new', query: returnToQuery(listReturnTo.value) }
  : undefined)

const bookingTo = (id: number) => ({ path: `/appointments/${id}`, query: returnToQuery(listReturnTo.value) })

const dayRangeLabel = computed(() => formatCalendarDate(day.value))

defineExpose({
  day,
  state,
  typeId,
  total,
  displayTotal,
  hasData: computed(() => Boolean(bookings.data.value)),
  createTo,
})
</script>

<template>
  <div class="liwan-page-stack">
    <UAlert
      v-if="searchTruncated"
      color="info"
      variant="subtle"
      icon="i-lucide-info"
      :title="t('appointments.list.searchTruncated', { limit: APPOINTMENT_SEARCH_LIMIT, total })"
      data-testid="appointments-search-truncated"
    />
    <SharedListCard>
    <template #filters>
      <SharedFilterBar
        embedded
        class="w-full"
        :active-count="activeFilterCount"
        :clear-label="t('appointments.list.clear')"
        :disabled="!hydrated"
        @clear="clearFilters"
      >
        <template #search>
          <UInput
            :model-value="searchQuery"
            icon="i-lucide-search"
            class="w-full"
            data-shortcut-search
            :placeholder="t('appointments.list.search')"
            :aria-label="t('appointments.list.search')"
            :disabled="!hydrated"
            data-testid="appointments-search"
            @update:model-value="value => writeQuery({ q: String(value) || undefined })"
          >
            <template v-if="searchQuery" #trailing>
              <UButton
                type="button"
                color="neutral"
                variant="link"
                size="sm"
                icon="i-lucide-x"
                :aria-label="t('appointments.list.clearSearch')"
                class="-me-1"
                @click="writeQuery({ q: undefined })"
              />
            </template>
          </UInput>
        </template>
        <SharedDateField
          class="w-full md:w-40"
          :model-value="day"
          :disabled="!hydrated"
          :aria-label="t('appointments.list.day')"
          data-testid="appointments-day"
          @update:model-value="value => writeQuery({ day: value ?? undefined })"
        />
        <USelect
          :model-value="state ?? ALL"
          :items="stateItems"
          icon="i-lucide-activity"
          class="w-full md:w-44"
          :aria-label="t('appointments.list.state')"
          :disabled="!hydrated"
          data-testid="appointments-state"
          @update:model-value="value => writeQuery({ state: value === ALL ? undefined : String(value) })"
        />
        <USelect
          :model-value="typeId ? String(typeId) : ALL"
          :items="typeItems"
          icon="i-lucide-calendar-clock"
          class="w-full md:w-48"
          :aria-label="t('appointments.list.type')"
          :disabled="!hydrated"
          data-testid="appointments-type"
          @update:model-value="value => writeQuery({ type_id: value === ALL ? undefined : String(value) })"
        />
        <template #scope>
          <SharedTimelineControls
            :range-label="dayRangeLabel"
            @prev="step(-1)"
            @today="writeQuery({ day: localIsoDay() })"
            @next="step(1)"
          />
        </template>
      </SharedFilterBar>
    </template>

    <SharedDataTable
      bare
      :rows="items"
      :columns="columns"
      row-key="id"
      :row-to="row => bookingTo(row.id)"
      :loading="bookings.isLoading.value"
      :error="bookings.error.value"
      :empty-text="t(activeFilterCount ? 'app.noResults' : 'appointments.list.empty')"
      :caption="t('appointments.title')"
      data-testid="appointments-table"
      @retry="bookings.refetch()"
    >
      <template #record-cell="{ row }">
        <SharedRecordNumber :value="row.original.reference ?? row.original.id" />
      </template>
      <template #requester_name-cell="{ row }">
        <NuxtLink
          :to="bookingTo(row.original.id)"
          class="block min-w-0 truncate text-base font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          :title="row.original.requester_name"
        >{{ row.original.requester_name }}</NuxtLink>
      </template>
      <template #type_name-cell="{ row }">
        <span class="block truncate text-muted" :title="row.original.type_name">{{ row.original.type_name }}</span>
      </template>
      <template #start-cell="{ row }">
        <bdi v-if="row.original.start" dir="ltr" class="tabular-nums">{{ bookingDateTime(row.original.start, row.original.timezone) }}</bdi>
        <span v-else class="text-muted">{{ t('appointments.list.unscheduled') }}</span>
      </template>
      <template #state-cell="{ row }">
        <SharedStatusBadge :tone="appointmentStateTone(row.original.state)" :label="t(`appointments.state.${row.original.state}`)" />
      </template>
      <template #mobile-row="{ row }">
        <NuxtLink :to="bookingTo(row.id)" class="grid min-w-0 gap-2 focus-visible:outline-none">
          <div class="flex min-w-0 items-start justify-between gap-2">
            <span class="min-w-0 break-words font-semibold text-highlighted">{{ row.requester_name }}</span>
            <SharedStatusBadge :tone="appointmentStateTone(row.state)" :label="t(`appointments.state.${row.state}`)" class="shrink-0" />
          </div>
          <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
            <SharedRecordNumber :value="row.reference ?? row.id" />
            <span class="truncate" :title="row.type_name">{{ row.type_name }}</span>
            <bdi v-if="row.start" dir="ltr" class="tabular-nums">{{ bookingDateTime(row.start, row.timezone) }}</bdi>
            <span v-else>{{ t('appointments.list.unscheduled') }}</span>
          </div>
        </NuxtLink>
      </template>
      <template #emptyAction>
        <UButton
          v-if="activeFilterCount"
          color="neutral"
          variant="outline"
          icon="i-lucide-rotate-ccw"
          :label="t('appointments.list.clear')"
          :disabled="!hydrated"
          @click="clearFilters"
        />
        <UButton
          v-if="createTo"
          :to="createTo"
          icon="i-lucide-plus"
          :label="t('appointments.list.new')"
          :disabled="!hydrated"
          data-testid="appointments-empty-new"
        />
        <UButton
          v-if="day !== today"
          color="neutral"
          variant="outline"
          icon="i-lucide-calendar-days"
          :label="t('appointments.list.today')"
          :disabled="!hydrated"
          data-testid="appointments-empty-today"
          @click="writeQuery({ day: localIsoDay() })"
        />
      </template>
    </SharedDataTable>

    <template v-if="!bookings.error.value && items.length" #footer>
      <SharedListFooter
        :count-label="t('appointments.list.footer', { shown: items.length, total: displayTotal }, displayTotal)"
        count-test-id="appointments-result-count"
        :page="page"
        :pages="pages"
        :disabled="bookings.isFetching.value || !hydrated"
        @update:page="setPage"
      />
    </template>
    </SharedListCard>
  </div>
</template>
