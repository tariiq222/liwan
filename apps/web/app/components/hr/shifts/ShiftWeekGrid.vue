<script setup lang="ts">
import type { HrShiftSchedule, HrShiftWeek } from '@/composables/useHrShifts'
import { shiftColorVar } from '@/utils/hrShiftColor'

// One row per employee, one column per day of the week. A manager sets the whole week of a row
// from its schedule select (`schedules` given); without it the grid only reads.
const props = withDefaults(defineProps<{
  weeks: HrShiftWeek[]
  caption: string
  schedules?: HrShiftSchedule[]
  /** A week is being saved: every selector waits, so no choice is dropped silently. */
  busy?: boolean
  /** The employee whose week schedule request is currently in flight. */
  pendingEmployeeId?: number | null
  /** Off where the only row is the reader's own week. */
  showEmployee?: boolean
}>(), { showEmployee: true })
const emit = defineEmits<{ set: [employeeId: number, scheduleId: number] }>()
const { t, locale } = useI18n()

const dayHeads = computed(() => (props.weeks[0]?.days ?? []).map((day) => {
  const date = new Date(`${day.date}T00:00:00Z`)
  return {
    date: day.date,
    label: new Intl.DateTimeFormat(locale.value, { weekday: 'short', day: 'numeric', timeZone: 'UTC' }).format(date),
  }
}))
const dayHeadLabels = computed(() => new Map(dayHeads.value.map(head => [head.date, head.label])))
const scheduleItems = computed(() => (props.schedules ?? []).map(schedule => ({ value: schedule.id, label: schedule.name })))
const scheduleIds = computed(() => new Set((props.schedules ?? []).map(schedule => schedule.id)))

function activeScheduleId(week: HrShiftWeek): number | undefined {
  if (!week.days.length || week.days.some(day => !day.schedule)) return undefined
  const ids = new Set(week.days.map(day => day.schedule!.id))
  if (ids.size !== 1) return undefined
  const [only] = ids
  return only !== undefined && scheduleIds.value.has(only) ? only : undefined
}

/** The stripe colour of a scheduled day; a day off has none. */
function stripe(day: HrShiftWeek['days'][number]): string | null {
  return day.shifts.length && day.schedule ? shiftColorVar(day.schedule.color) : null
}

function weekHours(week: HrShiftWeek): string {
  return t('hrShifts.weekHours', { hours: new Intl.NumberFormat('en', { maximumFractionDigits: 2 }).format(week.week_hours) })
}

function hours(value: number): string {
  const whole = Math.floor(value)
  const minutes = Math.round((value - whole) * 60)
  return `${String(whole).padStart(2, '0')}:${String(minutes).padStart(2, '0')}`
}
</script>

<template>
  <div class="hidden overflow-x-auto md:block">
    <table class="w-full text-sm" data-testid="hr-shifts-week-grid">
      <caption class="sr-only">{{ caption }}</caption>
      <thead>
        <tr class="bg-muted text-start text-muted">
          <th v-if="showEmployee" scope="col" class="px-3 py-2.5 text-start text-xs font-medium">{{ t('hrShifts.columns.employee') }}</th>
          <th v-for="head in dayHeads" :key="head.date" scope="col" class="px-3 py-2.5 text-start text-xs font-medium">{{ head.label }}</th>
          <th v-if="schedules" scope="col" class="px-3 py-2.5 text-start text-xs font-medium">{{ t('hrShifts.setWeek') }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="week in weeks" :key="week.employee.id" class="border-t border-default align-top transition-colors hover:bg-(--liwan-row-hover)">
          <th v-if="showEmployee" scope="row" class="px-3 py-2.5 text-start font-semibold text-highlighted">
            {{ week.employee.name }}
            <p v-if="week.job_title" class="text-xs font-normal text-muted" data-testid="hr-shifts-job-title">{{ week.job_title }}</p>
            <p class="text-xs font-normal text-muted">{{ weekHours(week) }}</p>
          </th>
          <td
            v-for="day in week.days"
            :key="day.date"
            class="px-3 py-2.5"
            :class="{ 'border-s-[3px]': stripe(day) }"
            :style="{ borderInlineStartColor: stripe(day) ?? undefined }"
          >
            <template v-if="day.shifts.length">
              <p class="text-xs text-muted">{{ day.schedule?.name }}</p>
              <p
                v-for="(shift, index) in day.shifts"
                :key="index"
                class="tabular-nums"
                :class="shift.day_period === 'lunch' ? 'text-muted' : ''"
                dir="ltr"
              >
                {{ hours(shift.hour_from) }}–{{ hours(shift.hour_to) }}
                <span v-if="shift.day_period === 'lunch'" dir="auto">({{ t('hrShifts.periods.lunch') }})</span>
              </p>
            </template>
            <span v-else class="text-muted">{{ t('hrShifts.dayOff') }}</span>
          </td>
          <td v-if="schedules" class="px-3 py-2.5">
            <USelect
              :model-value="activeScheduleId(week)"
              :items="scheduleItems"
              :placeholder="t('hrShifts.setWeek')"
              :aria-label="t('hrShifts.setWeekFor', { name: week.employee.name })"
              :disabled="busy"
              :loading="pendingEmployeeId === week.employee.id"
              class="min-w-40"
              @update:model-value="(value: number) => emit('set', week.employee.id, value)"
            />
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  <div class="grid divide-y divide-default md:hidden" data-testid="hr-shifts-week-mobile">
    <article v-for="week in weeks" :key="week.employee.id" class="space-y-3 p-4">
      <div v-if="showEmployee || schedules" class="flex flex-wrap items-center justify-between gap-2">
        <div v-if="showEmployee">
          <p class="font-semibold text-highlighted">{{ week.employee.name }}</p>
          <p v-if="week.job_title" class="text-xs text-muted" data-testid="hr-shifts-job-title">{{ week.job_title }}</p>
          <p class="text-xs text-muted">{{ weekHours(week) }}</p>
        </div>
        <USelect
          v-if="schedules"
          :model-value="activeScheduleId(week)"
          :items="scheduleItems"
          :placeholder="t('hrShifts.setWeek')"
          :aria-label="t('hrShifts.setWeekFor', { name: week.employee.name })"
          :disabled="busy"
          :loading="pendingEmployeeId === week.employee.id"
          class="w-full sm:w-48"
          @update:model-value="(value: number) => emit('set', week.employee.id, value)"
        />
      </div>
      <dl class="grid gap-1.5 text-sm">
        <div
          v-for="day in week.days"
          :key="day.date"
          class="flex items-start justify-between gap-3 border-t border-default/60 pt-1.5 first:border-t-0 first:pt-0"
          :class="{ 'border-s-[3px] ps-2': stripe(day) }"
          :style="{ borderInlineStartColor: stripe(day) ?? undefined }"
        >
          <dt class="shrink-0 text-xs font-medium text-muted">{{ dayHeadLabels.get(day.date) ?? day.date }}</dt>
          <dd class="min-w-0 text-end">
            <template v-if="day.shifts.length">
              <p v-if="day.schedule?.name" class="text-xs text-muted">{{ day.schedule.name }}</p>
              <p
                v-for="(shift, index) in day.shifts"
                :key="index"
                class="tabular-nums"
                :class="shift.day_period === 'lunch' ? 'text-muted' : 'text-highlighted'"
                dir="ltr"
              >
                {{ hours(shift.hour_from) }}–{{ hours(shift.hour_to) }}
                <span v-if="shift.day_period === 'lunch'" dir="auto">({{ t('hrShifts.periods.lunch') }})</span>
              </p>
            </template>
            <span v-else class="text-xs text-muted">{{ t('hrShifts.dayOff') }}</span>
          </dd>
        </div>
      </dl>
    </article>
  </div>
</template>
