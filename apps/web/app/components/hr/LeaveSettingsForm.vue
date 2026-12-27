<script setup lang="ts">
import type { HrLeaveSettings } from '@liwan/contracts'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'

// The company policies for cancelling an approved leave and for who approves a request, one card each. A card saves
// its own field with the newest revision the page knows: a save after someone else's answers 409, keeps the draft and
// locks the card until the current policy is reloaded. A published leave approval process overrides the approval
// mode, so that card says so; the query is the one the settings page already runs for its stages card.
const props = defineProps<{ settings: HrLeaveSettings; canEdit: boolean; reloadSettings: () => Promise<HrLeaveSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const editable = computed(() => props.canEdit && !supportLocked.value)
const { mutateAsync: saveSettings } = useSaveHrLeaveSettings()
const { data: approval } = useHrLeaveApprovalProcess(() => props.canEdit)
const published = computed(() => Boolean(approval.value?.process))
const editProcessActions = computed(() => approval.value?.href
  ? [{ label: t('hr.leaveSettings.editProcess'), to: approval.value.href, color: 'neutral' as const, variant: 'link' as const }]
  : [])

type Draft = { cancellation_policy: HrLeaveSettings['cancellation_policy'] }
const { draft, state, save, revert, reload } = useSettingsForm<HrLeaveSettings, Draft>({
  source: () => props.settings,
  read: ({ cancellation_policy }) => ({ cancellation_policy }),
  save: (values, { approval_mode, revision }) => saveSettings({ cancellation_policy: values.cancellation_policy, approval_mode, revision }),
  reload: () => props.reloadSettings(),
})
type ApprovalDraft = { approval_mode: HrLeaveSettings['approval_mode'] }
const { draft: approvalDraft, state: approvalState, save: saveApproval, revert: revertApproval, reload: reloadApproval } = useSettingsForm<HrLeaveSettings, ApprovalDraft>({
  source: () => props.settings,
  read: ({ approval_mode }) => ({ approval_mode }),
  save: (values, { cancellation_policy, revision }) => saveSettings({ cancellation_policy, approval_mode: values.approval_mode, revision }),
  reload: () => props.reloadSettings(),
})
const isLocked = ({ saving, reloading, conflict }: typeof state.value) => !hydrated.value || !editable.value || saving || reloading || conflict
const locked = computed(() => isLocked(state.value))
const approvalLocked = computed(() => isLocked(approvalState.value))
const options = computed(() => [
  { value: 'manager_approval', label: t('hr.leaveSettings.managerApproval'), description: t('hr.leaveSettings.managerApprovalHint') },
  { value: 'direct_employee', label: t('hr.leaveSettings.directEmployee'), description: t('hr.leaveSettings.directEmployeeHint') },
  { value: 'manager_only', label: t('hr.leaveSettings.managerOnly'), description: t('hr.leaveSettings.managerOnlyHint') },
])
const approvalOptions = computed(() => [
  { value: 'manager_then_hr', label: t('hr.leaveSettings.managerThenHr'), description: t('hr.leaveSettings.managerThenHrHint') },
  { value: 'hr_only', label: t('hr.leaveSettings.hrOnly'), description: t('hr.leaveSettings.hrOnlyHint') },
])
async function submit() {
  if (!hydrated.value || !editable.value) return
  await save()
}
async function submitApproval() {
  if (!hydrated.value || !editable.value) return
  await saveApproval()
}
</script>

<template>
  <SharedSettingsCard id="leave-policy" v-bind="state" :title="t('hr.leaveSettings.title')" :description="supportReason ?? t('hr.leaveSettings.hint')" :can-edit="editable" @save="submit" @revert="revert" @reload="reload">
    <SharedSettingRow id="leave-cancellation-policy" stacked :label="t('hr.leaveSettings.reference')" :description="t('hr.leaveSettings.defaultHint')">
      <SharedOptionCards v-model="draft.cancellation_policy" :options="options" :label="t('hr.leaveSettings.reference')" :disabled="locked" />
    </SharedSettingRow>
  </SharedSettingsCard>
  <SharedSettingsCard id="leave-approval-mode" v-bind="approvalState" :title="t('hr.leaveSettings.approvalTitle')" :description="supportReason ?? (published ? undefined : t('hr.leaveSettings.approvalHint'))" :can-edit="editable" @save="submitApproval" @revert="revertApproval" @reload="reloadApproval">
    <SharedSettingRow id="leave-approval-path" stacked :label="t('hr.leaveSettings.approvalReference')">
      <div class="grid gap-3">
        <UAlert v-if="published" color="info" variant="subtle" icon="i-lucide-info" :description="t('hr.leaveSettings.publishedProcess')" :actions="editProcessActions" data-testid="hr-leave-approval-overridden" />
        <SharedOptionCards v-model="approvalDraft.approval_mode" :options="approvalOptions" :label="t('hr.leaveSettings.approvalReference')" :disabled="approvalLocked" />
      </div>
    </SharedSettingRow>
  </SharedSettingsCard>
</template>
