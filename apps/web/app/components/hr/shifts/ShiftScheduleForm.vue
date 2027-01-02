<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { HrShiftColorSchema, type HrShiftAttendance, type HrShiftSchedule } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { SHIFT_WEEK_START } from '@/utils/hrShiftWeek'
import { shiftColorVar } from '@/utils/hrShiftColor'
import { useCreateHrShiftSchedule, useUpdateHrShiftSchedule } from '@/composables/useHrShifts'
import ShiftAttendanceEditor from '@/components/hr/shifts/ShiftAttendanceEditor.vue'

// One work schedule: its name, its timezone, its grid colour and its work-time lines. The same form creates
// (`/hr/shifts/schedules/new`) and edits (the schedule record page); saving returns to backTo.
// The company default schedule belongs to the work-week settings, so here it offers its colour alone.
const props = defineProps<{ schedule?: HrShiftSchedule | null; backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { me } = useMe()
const create = useCreateHrShiftSchedule()
const update = useUpdateHrShiftSchedule()
const colorOnly = computed(() => props.schedule?.is_default ?? false)
const isPending = computed(() => create.isPending.value || update.isPending.value)

const DEFAULT_LINE: HrShiftAttendance = { dayofweek: SHIFT_WEEK_START, day_period: 'morning', hour_from: 8, hour_to: 12, week_type: null }
const initialName = props.schedule?.name ?? ''
const initialTz = props.schedule?.tz ?? me.value?.tz ?? 'UTC'
const initialAttendances = JSON.stringify(props.schedule?.attendances ?? [DEFAULT_LINE])

const initialColor = props.schedule?.color ?? 'none'

const name = ref(initialName)
const color = ref(initialColor)
const tz = ref(initialTz)
const attendances = ref<HrShiftAttendance[]>(
  props.schedule ? props.schedule.attendances.map(line => ({ ...line })) : [{ ...DEFAULT_LINE }],
)
const attempted = ref(false)
const saved = ref(false)
const error = ref('')
const serverField = ref('')

const dirty = computed(() => !saved.value && (
  name.value.trim() !== initialName.trim()
  || tz.value.trim() !== initialTz.trim()
  || color.value !== initialColor
  || JSON.stringify(attendances.value) !== initialAttendances
))
const colorItems = computed(() => HrShiftColorSchema.options.map(value => ({ value, label: t(`hrShifts.colors.${value}`) })))
const nameError = computed(() => attempted.value && !name.value.trim() ? t('hrShifts.form.nameRequired') : fieldError('name'))
const tzError = computed(() => attempted.value && !tz.value.trim() ? t('hrShifts.form.tzRequired') : fieldError('tz'))
const linesError = computed(() => attempted.value && !attendances.value.length ? t('hrShifts.form.lineRequired') : fieldError('attendances') ?? fieldError('hour_to'))

function fieldError(field: string) {
  return serverField.value === field ? error.value : undefined
}

async function submit() {
  if (!hydrated.value || isPending.value) return
  attempted.value = true
  error.value = ''
  serverField.value = ''
  if (!colorOnly.value) {
    if (!name.value.trim() || !tz.value.trim() || !attendances.value.length) return
    if (attendances.value.some(line => line.hour_to < line.hour_from)) {
      error.value = t('hrShifts.form.hoursOrder')
      return
    }
  }
  const body = { name: name.value.trim(), tz: tz.value.trim(), color: color.value, attendances: attendances.value }
  try {
    if (props.schedule) await update.mutateAsync({ id: props.schedule.id, patch: colorOnly.value ? { color: color.value } : body })
    else await create.mutateAsync({ ...body, two_weeks: false })
    saved.value = true
    await nextTick()
    emit('saved')
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : t('errors.generic')
    serverField.value = cause instanceof ApiError ? cause.field ?? '' : ''
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm novalidate :state="{ name, tz, color, attendances }" class="liwan-form" method="post" data-testid="hr-shift-schedule-form" @submit="submit">
    <UAlert v-if="error && !serverField" role="alert" color="error" variant="subtle" :title="error" />
    <SharedFormSection panel :title="t('hrShifts.form.scheduleSection')">
      <div class="grid gap-4">
        <UFormField v-if="!colorOnly" :label="t('hrShifts.form.name')" name="hr-shift-schedule-name" required :error="nameError">
          <UInput
            id="hr-shift-schedule-name"
            v-model="name"
            class="w-full"
            :disabled="!hydrated || isPending"
            data-testid="hr-shift-schedule-name"
          />
        </UFormField>
        <UFormField v-if="!colorOnly" :label="t('hrShifts.form.tz')" name="hr-shift-schedule-tz" required :error="tzError" :help="t('hrShifts.form.tzHint')">
          <UInput
            id="hr-shift-schedule-tz"
            v-model="tz"
            dir="ltr"
            class="w-full"
            :disabled="!hydrated || isPending"
            data-testid="hr-shift-schedule-tz"
          />
        </UFormField>
        <UFormField :label="t('hrShifts.form.color')" name="hr-shift-schedule-color" :error="fieldError('color')" :help="t('hrShifts.form.colorHint')">
          <URadioGroup
            v-model="color"
            :items="colorItems"
            orientation="horizontal"
            :disabled="!hydrated || isPending"
            :ui="{ fieldset: 'flex-wrap gap-x-4 gap-y-2' }"
            data-testid="hr-shift-schedule-color"
          >
            <template #label="{ item }">
              <span class="inline-flex items-center gap-1.5">
                <span v-if="shiftColorVar(item.value)" aria-hidden="true" class="size-2.5 rounded-full" :style="{ backgroundColor: shiftColorVar(item.value)! }" />
                {{ item.label }}
              </span>
            </template>
          </URadioGroup>
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormSection v-if="!colorOnly" panel :title="t('hrShifts.form.attendances')" :description="t('hrShifts.form.attendancesHint')">
      <ShiftAttendanceEditor v-model="attendances" :disabled="!hydrated || isPending" />
      <p v-if="linesError" class="text-error text-sm">{{ linesError }}</p>
    </SharedFormSection>
    <SharedFormActions>
      <span v-if="!colorOnly" class="text-muted text-xs">{{ t('hrShifts.form.requiredHint') }}</span>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
        <UButton
          type="submit"
          color="primary"
          :disabled="!hydrated || isPending"
          :loading="isPending"
          :label="props.schedule ? t('hrShifts.form.save') : t('hrShifts.form.create')"
          data-testid="hr-shift-schedule-submit"
        />
      </div>
    </SharedFormActions>
  </UForm>
</template>
