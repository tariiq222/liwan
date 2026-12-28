<script setup lang="ts">
import type { HrShiftSettings } from '@liwan/contracts'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { formatTimezoneLabel } from '@/utils/timezones'

// The calendar-day reference of the company (its timezone, or each user's).
// It saves with the revision the manager read: a save after someone else's answers 409, keeps the draft and locks the
// card until the current settings are reloaded.
const props = defineProps<{ settings: HrShiftSettings; canEdit: boolean; reloadSettings: () => Promise<HrShiftSettings> }>()
const { t, te } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: saveSettings } = usePatchHrShiftSettings()

type Draft = { day_reference: HrShiftSettings['day_reference'] }
const { draft, state, save, revert, reload } = useSettingsForm<HrShiftSettings, Draft>({
  source: () => props.settings,
  read: settings => ({ day_reference: settings.day_reference }),
  save: (values, latest) => saveSettings({ day_reference: values.day_reference, revision: latest.revision }),
  reload: () => props.reloadSettings(),
})
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading || state.value.conflict)
const companyTimezoneLabel = computed(() => formatTimezoneLabel(props.settings.company_timezone, t, te))
const items = computed(() => [
  { value: 'company', label: t('hr.shiftSettings.company') },
  { value: 'user', label: t('hr.shiftSettings.user') },
])
async function submit() {
  if (!hydrated.value || !props.canEdit) return
  await save()
}
</script>

<template>
  <SharedSettingsCard id="shift-reference" v-bind="state" :title="t('hr.shiftSettings.title')" :description="t('hr.shiftSettings.hint')" :can-edit="canEdit" @save="submit" @revert="revert" @reload="reload">
    <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
    <UFormField :label="t('hr.shiftSettings.reference')" name="shift-day-reference" :help="t('hr.shiftSettings.defaultHint', { timezone: companyTimezoneLabel })">
      <USelect id="shift-day-reference" v-model="draft.day_reference" class="w-full" :items="items" :disabled="locked" />
    </UFormField>
    </div>
  </SharedSettingsCard>
</template>
