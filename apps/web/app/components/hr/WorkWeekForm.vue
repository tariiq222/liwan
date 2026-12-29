<script setup lang="ts">
import { HrWorkSchedulePatchSchema, type HrWorkSchedule, type HrShiftAttendance } from '@liwan/contracts'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { usePatchHrWorkSchedule, useSwitchHrWorkScheduleDefault } from '@/composables/useHrWorkSchedule'
import ShiftAttendanceEditor from '@/components/hr/shifts/ShiftAttendanceEditor.vue'

const props = defineProps<{ settings: HrWorkSchedule; canEdit: boolean; reloadSettings: () => Promise<HrWorkSchedule> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const patch = usePatchHrWorkSchedule()
const changeDefault = useSwitchHrWorkScheduleDefault()
type Draft = { default_schedule_id: number | null; name: string; tz: string; attendances: HrShiftAttendance[] }
const { draft, state, save, revert, reload } = useSettingsForm<HrWorkSchedule, Draft>({
  source: () => props.settings,
  read: settings => ({ default_schedule_id: settings.default_schedule?.id ?? null, name: settings.default_schedule?.name ?? '', tz: settings.default_schedule?.tz ?? 'UTC', attendances: settings.default_schedule?.attendances ?? [] }),
  save: values => patch.mutateAsync(HrWorkSchedulePatchSchema.parse(values)),
  reload: () => props.reloadSettings(),
})
const defaultForm = useSettingsForm<HrWorkSchedule, { id: number | null }>({
  source: () => props.settings,
  read: settings => ({ id: settings.default_schedule?.id ?? null }),
  save: values => changeDefault.mutateAsync({ default_schedule_id: values.id as number }),
  reload: () => props.reloadSettings(),
})
const selectedDefault = computed({ get: () => defaultForm.draft.value.id ?? undefined, set: (value: number | undefined) => { defaultForm.draft.value.id = value ?? null } })
const defaultState = defaultForm.state
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading || state.value.conflict || defaultState.value.saving || defaultState.value.reloading || defaultState.value.conflict)
const scheduleItems = computed(() => props.settings.choices.map(choice => ({ value: choice.id, label: choice.name })))
async function submit() {
  if (locked.value || defaultState.value.dirty) return
  await save()
}
async function switchDefault() {
  if (locked.value || state.value.dirty || !selectedDefault.value) return
  await defaultForm.save()
}
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <SharedSettingsCard v-if="settings.default_schedule" id="work-week-calendar" v-bind="state" :title="t('hr.workWeek.title')" :description="t('hr.workWeek.hint')" :can-edit="canEdit && !defaultState.dirty" @save="submit" @revert="revert" @reload="reload">
      <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
        <UFormField :label="t('hr.workWeek.name')" name="work-week-name" required>
          <UInput id="work-week-name" v-model="draft.name" class="w-full" :disabled="locked || defaultState.dirty" />
        </UFormField>
        <UFormField :label="t('hr.workWeek.timezone')" name="work-week-timezone" required>
          <UInput id="work-week-timezone" v-model="draft.tz" class="w-full" dir="ltr" :disabled="locked || defaultState.dirty" />
        </UFormField>
      </div>
      <ShiftAttendanceEditor v-model="draft.attendances" :disabled="locked || defaultState.dirty" />
      <p class="text-sm text-muted">{{ t('hr.workWeek.otherSchedules', { count: settings.other_schedule_employee_count }, settings.other_schedule_employee_count) }}</p>
    </SharedSettingsCard>
    <SharedSettingsCard id="work-week-default" v-bind="defaultState" :title="t('hr.workWeek.defaultSchedule')" :description="t('hr.workWeek.defaultHint')" :can-edit="canEdit && !state.dirty" @save="switchDefault" @revert="defaultForm.revert" @reload="defaultForm.reload">
      <UFormField :label="t('hr.workWeek.defaultSchedule')" name="work-week-default">
        <USelect id="work-week-default" v-model="selectedDefault" class="w-full" :items="scheduleItems" :disabled="locked || state.dirty || !scheduleItems.length" />
      </UFormField>
    </SharedSettingsCard>
  </div>
</template>
