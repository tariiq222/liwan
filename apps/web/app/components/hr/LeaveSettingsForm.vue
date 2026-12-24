<script setup lang="ts">
import type { HrLeaveSettings } from '@liwan/contracts'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'

// The company policy for cancelling an approved leave. It saves with the revision the manager read: a save after
// someone else's answers 409, keeps the draft and locks the card until the current policy is reloaded.
const props = defineProps<{ settings: HrLeaveSettings; canEdit: boolean; reloadSettings: () => Promise<HrLeaveSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const editable = computed(() => props.canEdit && !supportLocked.value)
const { mutateAsync: saveSettings } = useSaveHrLeaveSettings()

type Draft = { cancellation_policy: HrLeaveSettings['cancellation_policy'] }
const { draft, state, save, revert, reload } = useSettingsForm<HrLeaveSettings, Draft>({
  source: () => props.settings,
  read: ({ cancellation_policy }) => ({ cancellation_policy }),
  save: (values, latest) => saveSettings({ cancellation_policy: values.cancellation_policy, revision: latest.revision }),
  reload: () => props.reloadSettings(),
})
const locked = computed(() => !hydrated.value || !editable.value || state.value.saving || state.value.reloading || state.value.conflict)
const options = computed(() => [
  { value: 'manager_approval', label: t('hr.leaveSettings.managerApproval'), description: t('hr.leaveSettings.managerApprovalHint') },
  { value: 'direct_employee', label: t('hr.leaveSettings.directEmployee'), description: t('hr.leaveSettings.directEmployeeHint') },
  { value: 'manager_only', label: t('hr.leaveSettings.managerOnly'), description: t('hr.leaveSettings.managerOnlyHint') },
])
async function submit() {
  if (!hydrated.value || !editable.value) return
  await save()
}
</script>

<template>
  <SharedSettingsCard id="leave-policy" v-bind="state" :title="t('hr.leaveSettings.title')" :description="supportReason ?? t('hr.leaveSettings.hint')" :can-edit="editable" @save="submit" @revert="revert" @reload="reload">
    <SharedSettingRow id="leave-cancellation-policy" stacked :label="t('hr.leaveSettings.reference')" :description="t('hr.leaveSettings.defaultHint')">
      <SharedOptionCards v-model="draft.cancellation_policy" :options="options" :label="t('hr.leaveSettings.reference')" :disabled="locked" />
    </SharedSettingRow>
  </SharedSettingsCard>
</template>
