<script setup lang="ts">
import type { AppointmentBookingRow, AppointmentBookingState } from '@liwan/contracts'
import { formatCalendarDate, formatLiwanTime } from '@liwan/ui/app/composables/calendarDate'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { useAppointmentBookings } from '@/composables/appointments/useAppointments'
import { useAppointmentTypes } from '@/composables/appointments/useAppointmentTypes'
import { appointmentStateTone } from '@/utils/appointmentKpis'
import { appointmentListQuery } from '@/utils/appointmentList'

type CalendarScale = 'month' | 'week' | 'day'

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()

const ALL = '__all__'
const CALENDAR_LIMIT = 200
const allowed = computed(() => can('appointments.bookings.read'))
const canRead = computed(() => hydrated.value && allowed.value)

const scale = computed<CalendarScale>(() => {
  const raw = route.query.scale
  return raw === 'week' || raw === 'day' ? raw : 'month'
})

const anchorDay = computed(() => {
  const raw = route.query.day
  return typeof raw === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(raw) ? raw : localIsoDay()
})

const state = computed<AppointmentBookingState | undefined>(() => {
  const raw = route.query.state
  return raw === 'pending' || raw === 'scheduled' || raw === 'confirmed' || raw === 'canceled' ? raw : undefined
})

const typeId = computed(() => {
  const value = Number(route.query.type_id)
  return Number.isSafeInteger(value) && value > 0 ? value : undefined
})

const weekStart = computed(() => (locale.value === 'ar' ? 0 : 1))

function parseIsoDay(iso: string): Date {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y!, m! - 1, d!)
}

function addDays(base: Date, delta: number): Date {
  return new Date(base.getFullYear(), base.getMonth(), base.getDate() + delta)
}

const visibleRange = computed(() => {
  const anchor = parseIsoDay(anchorDay.value)
  if (scale.value === 'day') {
    const iso = localIsoDay(anchor)
    return { from: iso, to: iso }
  }
  if (scale.value === 'week') {
    const offset = (anchor.getDay() - weekStart.value + 7) % 7
    const start = addDays(anchor, -offset)
    const end = addDays(start, 6)
    return { from: localIsoDay(start), to: localIsoDay(end) }
  }
  const first = new Date(anchor.getFullYear(), anchor.getMonth(), 1)
  const last = new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0)
  return { from: localIsoDay(first), to: localIsoDay(last) }
})

const types = useAppointmentTypes({}, canRead)
const bookings = useAppointmentBookings(() => ({
  from: visibleRange.value.from,
  to: visibleRange.value.to,
  ...(state.value ? { state: state.value } : {}),
  ...(typeId.value ? { type_id: typeId.value } : {}),
  limit: CALENDAR_LIMIT,
  offset: 0,
}), canRead)

const selectedDay = ref<string>(anchorDay.value)
watch(anchorDay, (next) => { selectedDay.value = next })

const items = computed(() => bookings.data.value?.items ?? [])
const truncated = computed(() => (bookings.data.value?.total ?? 0) > CALENDAR_LIMIT)

function bookingDay(row: AppointmentBookingRow): string | null {
  if (!row.start) return null
  const parsed = new Date(row.start)
  return Number.isNaN(parsed.getTime()) ? null : localIsoDay(parsed)
}

const byDate = computed(() => {
  const map = new Map<string, AppointmentBookingRow[]>()
  for (const row of items.value) {
    const key = bookingDay(row)
    if (!key) continue
    const list = map.get(key) ?? []
    list.push(row)
    map.set(key, list)
  }
  for (const list of map.values()) {
    list.sort((a, b) => (a.start ? Date.parse(a.start) : 0) - (b.start ? Date.parse(b.start) : 0) || a.id - b.id)
  }
  return map
})

const agenda = computed(() => [...items.value].sort((a, b) => (a.start ? Date.parse(a.start) : 0) - (b.start ? Date.parse(b.start) : 0) || a.id - b.id))

const selectedBookings = computed(() => byDate.value.get(selectedDay.value) ?? [])

const weekdayLabels = computed(() => {
  const fmt = new Intl.DateTimeFormat(locale.value, { weekday: 'short', calendar: 'gregory' })
  return Array.from({ length: 7 }, (_, index) => {
    const day = (weekStart.value + index) % 7
    return fmt.format(new Date(Date.UTC(2024, 0, 7 + day)))
  })
})

const monthCells = computed(() => {
  const anchor = parseIsoDay(anchorDay.value)
  const year = anchor.getFullYear()
  const month = anchor.getMonth()
  const first = new Date(year, month, 1)
  const offset = (first.getDay() - weekStart.value + 7) % 7
  const daysInMonth = new Date(year, month + 1, 0).getDate()
  const todayKey = localIsoDay()
  const out: { key: string; day: number | null; today: boolean }[] = []
  for (let i = 0; i < offset; i++) out.push({ key: `p${i}`, day: null, today: false })
  for (let day = 1; day <= daysInMonth; day++) {
    const key = `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`
    out.push({ key, day, today: key === todayKey })
  }
  return out
})

const weekDays = computed(() => {
  const start = parseIsoDay(visibleRange.value.from)
  const todayKey = localIsoDay()
  return Array.from({ length: 7 }, (_, index) => {
    const date = addDays(start, index)
    const key = localIsoDay(date)
    return { key, day: date.getDate(), today: key === todayKey, label: weekdayLabels.value[index]! }
  })
})

const rangeLabel = computed(() => {
  const anchor = parseIsoDay(anchorDay.value)
  if (scale.value === 'day') return formatCalendarDate(anchorDay.value)
  if (scale.value === 'week') return `${formatCalendarDate(visibleRange.value.from)} – ${formatCalendarDate(visibleRange.value.to)}`
  return new Intl.DateTimeFormat(locale.value, { month: 'long', year: 'numeric', calendar: 'gregory' }).format(anchor)
})

const scales = computed(() => [
  { value: 'month', label: t('appointments.calendar.scales.month') },
  { value: 'week', label: t('appointments.calendar.scales.week') },
  { value: 'day', label: t('appointments.calendar.scales.day') },
])

const typeItems = computed(() => [
  { value: ALL, label: t('appointments.list.allTypes') },
  ...(types.data.value?.items ?? []).map(type => ({ value: String(type.id), label: type.name })),
])
const stateItems = computed(() => [
  { value: ALL, label: t('appointments.list.allStates') },
  ...(['pending', 'scheduled', 'confirmed', 'canceled'] as const).map(value => ({ value, label: t(`appointments.state.${value}`) })),
])
const activeFilterCount = computed(() => Number(Boolean(state.value)) + Number(Boolean(typeId.value)))

function writeQuery(patch: Record<string, string | null | undefined>) {
  void router.replace({ query: appointmentListQuery(route.query, patch, false) as Record<string, string | string[]> })
}

function shift(delta: number) {
  const anchor = parseIsoDay(anchorDay.value)
  if (scale.value === 'day') writeQuery({ day: localIsoDay(addDays(anchor, delta)) })
  else if (scale.value === 'week') writeQuery({ day: localIsoDay(addDays(anchor, delta * 7)) })
  else writeQuery({ day: localIsoDay(new Date(anchor.getFullYear(), anchor.getMonth() + delta, 1)) })
}

function goToday() {
  const today = localIsoDay()
  selectedDay.value = today
  writeQuery({ day: today })
}

function setScale(next: string) {
  writeQuery({ scale: next === 'month' ? undefined : next })
}

function localTime(value: string | null) {
  if (!value) return t('appointments.list.unscheduled')
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return ''
  return hydrated.value ? formatLiwanTime(parsed) : ''
}

const STATE_DOT: Record<string, string> = {
  neutral: 'bg-accented',
  info: 'bg-info',
  success: 'bg-success',
  warning: 'bg-warning',
  destructive: 'bg-error',
  primary: 'bg-primary',
}

function stateDot(value: AppointmentBookingState) {
  return STATE_DOT[appointmentStateTone(value)] ?? 'bg-accented'
}

const createTo = computed(() => can('appointments.bookings.write')
  ? { path: '/appointments/new', query: { ...returnToQuery(route.fullPath), day: selectedDay.value } }
  : undefined)

const bookingTo = (id: number) => ({ path: `/appointments/${id}`, query: returnToQuery(route.fullPath) })
</script>

<template>
  <SharedPageContainer v-if="!allowed">
    <SharedPageHeader :title="t('appointments.calendar.title')" />
    <SharedForbiddenState :description="t('errors.pageForbidden')" />
  </SharedPageContainer>

  <SharedTimelineFrame
    v-else
    :title="t('appointments.calendar.title')"
    :range-label="rangeLabel"
    :scale="scale"
    :scales="scales"
    @prev="shift(-1)"
    @next="shift(1)"
    @today="goToday"
    @update:scale="setScale"
  >
    <template #actions>
      <UButton
        v-if="createTo"
        icon="i-lucide-plus"
        :to="createTo"
        :label="t('appointments.list.new')"
        data-shortcut-create
        aria-keyshortcuts="c"
        :disabled="!hydrated"
        data-testid="appointments-calendar-new"
      />
    </template>

    <div class="grid min-w-0">
      <div class="border-b border-default px-(--liwan-card-pad-dense) py-3">
        <SharedFilterBar
          embedded
          class="w-full"
          :active-count="activeFilterCount"
          :clear-label="t('appointments.list.clear')"
          :disabled="!hydrated"
          @clear="writeQuery({ state: undefined, type_id: undefined })"
        >
          <USelect
            :model-value="state ?? ALL"
            :items="stateItems"
            icon="i-lucide-activity"
            class="w-full md:w-44"
            :aria-label="t('appointments.list.state')"
            :disabled="!hydrated"
            data-testid="appointments-calendar-state"
            @update:model-value="value => writeQuery({ state: value === ALL ? undefined : String(value) })"
          />
          <USelect
            :model-value="typeId ? String(typeId) : ALL"
            :items="typeItems"
            icon="i-lucide-calendar-clock"
            class="w-full md:w-48"
            :aria-label="t('appointments.list.type')"
            :disabled="!hydrated"
            data-testid="appointments-calendar-type"
            @update:model-value="value => writeQuery({ type_id: value === ALL ? undefined : String(value) })"
          />
        </SharedFilterBar>
      </div>

      <p v-if="truncated" class="px-(--liwan-card-pad-dense) py-3 text-sm text-warning" role="status">
        {{ t('appointments.calendar.truncated', { count: bookings.data.value?.total ?? CALENDAR_LIMIT }) }}
      </p>

      <SharedPageState :loading="bookings.isLoading.value" :error="bookings.error.value" @retry="bookings.refetch()">
        <div class="@container min-w-0">
          <!-- Mobile agenda or Day scale -->
          <div :class="scale === 'day' || state === 'pending' ? '' : '@xl:hidden'">
            <div v-if="!agenda.length" class="p-(--liwan-card-pad-dense)">
              <SharedEmptyState icon="i-lucide-calendar-days" :title="t('appointments.calendar.empty')" />
            </div>
            <ul v-else class="grid divide-y divide-default" data-testid="appointments-calendar-agenda">
              <li v-for="row in agenda" :key="row.id">
                <NuxtLink
                  :to="bookingTo(row.id)"
                  class="grid min-w-0 gap-1 px-(--liwan-card-pad-dense) py-3 hover:bg-(--liwan-row-hover) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary"
                >
                  <div class="flex min-w-0 items-start justify-between gap-2">
                    <span class="min-w-0 break-words font-semibold text-highlighted">{{ row.requester_name }}</span>
                    <SharedStatusBadge :tone="appointmentStateTone(row.state)" :label="t(`appointments.state.${row.state}`)" class="shrink-0" />
                  </div>
                  <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
                    <SharedRecordNumber :value="row.reference ?? row.id" />
                    <span>{{ row.type_name }}</span>
                    <bdi v-if="row.start" dir="ltr" class="tabular-nums">{{ localTime(row.start) }}</bdi>
                    <span v-else>{{ t('appointments.list.unscheduled') }}</span>
                  </div>
                </NuxtLink>
              </li>
            </ul>
          </div>

          <!-- Week scale desktop -->
          <div v-if="scale === 'week' && state !== 'pending'" class="hidden @xl:grid grid-cols-7" data-testid="appointments-calendar-week">
            <div
              v-for="col in weekDays"
              :key="col.key"
              class="grid min-h-64 content-start gap-2 border-e border-default p-(--liwan-subcard-pad) last:border-e-0"
              :class="{ 'bg-elevated/40': col.today }"
            >
              <div class="flex items-center justify-between gap-1 border-b border-default pb-2">
                <span class="text-xs font-medium text-muted">{{ col.label }}</span>
                <span
                  class="inline-flex size-6 items-center justify-center rounded-inner text-xs tabular-nums"
                  :class="col.today ? 'bg-primary font-semibold text-inverted' : 'text-muted'"
                >{{ col.day }}</span>
              </div>
              <NuxtLink
                v-for="row in (byDate.get(col.key) ?? [])"
                :key="row.id"
                :to="bookingTo(row.id)"
                class="grid gap-0.5 rounded-inner bg-elevated px-2 py-1.5 text-xs text-highlighted hover:bg-accented focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              >
                <div class="flex items-center gap-1.5">
                  <span class="size-1.5 shrink-0 rounded-full" :class="stateDot(row.state)" aria-hidden="true" />
                  <span class="truncate font-medium">{{ row.requester_name }}</span>
                </div>
                <bdi v-if="row.start" dir="ltr" class="text-muted tabular-nums">{{ localTime(row.start) }}</bdi>
              </NuxtLink>
            </div>
          </div>

          <!-- Month scale desktop -->
          <div v-if="scale === 'month' && state !== 'pending'" class="hidden @xl:grid @4xl:grid-cols-[minmax(0,1fr)_18rem]" data-testid="appointments-calendar-month">
            <div class="min-w-0 overflow-x-auto">
              <div class="min-w-[calc(var(--liwan-row-h)*14)]">
                <div class="grid grid-cols-7 border-b border-default bg-muted text-center text-xs font-medium text-muted">
                  <div v-for="label in weekdayLabels" :key="label" class="py-2">{{ label }}</div>
                </div>
                <div class="grid grid-cols-7">
                  <div
                    v-for="cell in monthCells"
                    :key="cell.key"
                    class="relative grid min-h-[calc(var(--liwan-row-h)*3)] content-start gap-1 border-e border-b border-default p-(--liwan-subcard-pad) last:border-e-0"
                    :class="{ 'ring-2 ring-inset ring-primary': cell.key === selectedDay }"
                  >
                    <button
                      v-if="cell.day"
                      type="button"
                      class="absolute inset-0 hover:bg-(--liwan-row-hover) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary"
                      :disabled="!hydrated"
                      :aria-pressed="cell.key === selectedDay"
                      :aria-label="t('appointments.calendar.dayCardSelect', { date: formatCalendarDate(cell.key) })"
                      @click="selectedDay = cell.key"
                    />
                    <span
                      v-if="cell.day"
                      class="pointer-events-none relative inline-flex size-6 items-center justify-center rounded-inner text-xs tabular-nums"
                      :class="cell.today ? 'bg-primary font-semibold text-inverted' : 'text-muted'"
                      aria-hidden="true"
                    >{{ cell.day }}</span>
                    <NuxtLink
                      v-for="row in (cell.day ? byDate.get(cell.key) ?? [] : [])"
                      :key="row.id"
                      :to="bookingTo(row.id)"
                      class="relative flex min-w-0 items-center gap-1.5 rounded-inner bg-elevated px-2 py-0.5 text-xs text-highlighted hover:bg-accented focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                    >
                      <span class="size-1.5 shrink-0 rounded-full" :class="stateDot(row.state)" aria-hidden="true" />
                      <span class="truncate">{{ row.requester_name }}</span>
                    </NuxtLink>
                  </div>
                </div>
              </div>
            </div>

            <aside class="min-w-0 border-t border-default p-(--liwan-card-pad-dense) @4xl:border-s @4xl:border-t-0" :aria-label="t('appointments.calendar.dayCardTitle')">
              <SharedRecordSection
                variant="list"
                :title="t('appointments.calendar.dayCardTitle')"
                :description="selectedDay ? formatCalendarDate(selectedDay) : t('appointments.calendar.dayCardHint')"
              >
                <template #actions>
                  <UBadge color="neutral" variant="subtle" class="shrink-0">
                    {{ t('appointments.calendar.dayCardCount', { count: selectedBookings.length }, selectedBookings.length) }}
                  </UBadge>
                </template>
                <p v-if="!selectedBookings.length" class="px-(--liwan-card-pad) py-4 text-sm text-muted">
                  {{ t('appointments.calendar.dayCardEmpty') }}
                </p>
                <div v-for="row in selectedBookings" :key="row.id" class="flex min-w-0 items-start justify-between gap-2 px-(--liwan-card-pad) py-3">
                  <div class="grid min-w-0 gap-1">
                    <NuxtLink :to="bookingTo(row.id)" class="break-words text-sm font-semibold text-highlighted hover:underline">
                      {{ row.requester_name }}
                    </NuxtLink>
                    <div class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
                      <bdi v-if="row.start" dir="ltr" class="tabular-nums">{{ localTime(row.start) }}</bdi>
                      <span>{{ row.type_name }}</span>
                      <SharedStatusBadge :tone="appointmentStateTone(row.state)" :label="t(`appointments.state.${row.state}`)" size="sm" />
                    </div>
                  </div>
                </div>
              </SharedRecordSection>
            </aside>
          </div>
        </div>
      </SharedPageState>
    </div>
  </SharedTimelineFrame>
</template>
