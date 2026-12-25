<script setup lang="ts">
import type { AppointmentSettings } from '@liwan/contracts'
import { cancelDraft, settingsPatch, type CancelDraft } from '@/composables/appointments/appointmentSettings'
import { useSaveAppointmentSettings } from '@/composables/appointments/useAppointmentSettings'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'

// Whether cancelling a booking requires choosing a reason; takes effect once at least one active cancel reason exists.
const props = defineProps<{
  settings: AppointmentSettings
  canEdit: boolean
  hasActiveReasons: boolean
  reloadSettings: () => Promise<AppointmentSettings>
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { mutateAsync: saveSettings } = useSaveAppointmentSettings()
const { draft, state, save, revert, reload } = useSettingsForm<AppointmentSettings, CancelDraft>({
  source: () => props.settings,
  read: cancelDraft,
  save: async (values, latest) => {
    const saved = await saveSettings(settingsPatch(latest, values))
    toast.add({ title: t('appointments.settings.saved'), color: 'success' })
    return saved
  },
  reload: () => props.reloadSettings(),
})
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading)
</script>

<template>
  <SharedSettingsCard
    id="cancellation"
    v-bind="state"
    :title="t('appointments.settings.cancellation.title')"
    :description="t('appointments.settings.cancellation.hint')"
    :can-edit="canEdit"
    data-testid="appointments-cancellation"
    @save="save"
    @revert="revert"
    @reload="reload"
  >
    <div class="grid gap-4">
      <SharedSettingRow
        :label="t('appointments.settings.cancellation.required')"
        :description="t('appointments.settings.cancellation.requiredHint')"
      >
        <USwitch
          id="appointments-cancel-reason-required"
          v-model="draft.cancel_reason_required"
          :disabled="locked"
          :aria-label="t('appointments.settings.cancellation.required')"
          data-testid="appointments-cancel-reason-required"
        />
      </SharedSettingRow>
      <UAlert
        v-if="draft.cancel_reason_required && !hasActiveReasons"
        role="status"
        color="info"
        variant="subtle"
        :description="t('appointments.settings.cancellation.needsReasonHint')"
        data-testid="appointments-cancel-reason-hint"
      />
    </div>
  </SharedSettingsCard>
</template>
