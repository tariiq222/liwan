<script setup lang="ts">
import { InboxSettingsPatchSchema, type InboxAssignmentPolicy, type InboxSettings, type InboxUnavailableRelease, type InboxVisibilityPolicy } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useInboxAutomationEnabled, useInboxModuleOff, useInboxTeamEnabled, useInboxTeamWritable } from '@/composables/inbox/inboxFeatures'
import { useUpdateInboxSettings } from '@/composables/inbox/useInboxSettings'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'

// Visibility, automatic closing, retention, who gets new conversations and the first-response alert: the tenant-wide
// policies of the inbox. The server enforces the visibility policy on every read, reply, export and download; this
// card only chooses it. The card saves through the settings page's one save bar.
const props = defineProps<{ settings: InboxSettings; canEdit: boolean; reloadSettings: () => Promise<InboxSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const { mutateAsync: saveSettings } = useUpdateInboxSettings()
// The first-response alert is part of the automation sub-feature: without it it takes no effect and the server accepts
// only its off value (0) or the value already saved, so the field stays visible, offers just those two choices, and says
// why beside them.
// A tenant that never held the module, or switched it off, is limited; a read-only one keeps what it has.
const automationReadable = useInboxAutomationEnabled()
const automationOff = useInboxModuleOff(() => 'inbox.automation')
// Who gets new conversations, the agent shifts and the release belong to the team module: while it is not writable they
// are read only and not saved, so the stored values stay.
const teamReadable = useInboxTeamEnabled()
const teamWritable = useInboxTeamWritable()

const POLICIES: readonly InboxVisibilityPolicy[] = ['assigned_only', 'department', 'all']
const ASSIGNMENTS: readonly InboxAssignmentPolicy[] = ['manual', 'round_robin', 'least_open']
const RELEASES: readonly InboxUnavailableRelease[] = ['keep', 'release']

const { draft, state, save, revert, reload } = useSettingsForm<InboxSettings, InboxSettings>({
  source: () => props.settings,
  read: settings => ({ ...settings }),
  save: (values) => {
    if (!InboxSettingsPatchSchema.safeParse(values).success) throw new ApiError(422, 'invalid', t('errors.generic'))
    const { assignment_policy, agent_shifts_enabled, unavailable_release, ...base } = values
    return saveSettings(teamWritable.value ? values : base)
  },
  reload: () => props.reloadSettings(),
})
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading)
const automationLimited = computed(() => !automationReadable.value || automationOff.value)
const automationReason = computed(() => (automationLimited.value ? t('inbox.settings.policy.automationLocked') : undefined))
const policyItems = computed(() => POLICIES.map(value => ({ value, label: t(`inbox.settings.policy.visibility.${value}`), description: t(`inbox.settings.policy.visibilityHint.${value}`) })))
const assignmentItems = computed(() => ASSIGNMENTS.map(value => ({
  value,
  label: t(`inbox.settings.policy.assignment.${value}`),
  description: t(`inbox.settings.policy.assignmentHint.${value}`),
})))
const firstResponseItems = computed(() => {
  const saved = props.settings.first_response_alert_minutes
  const items = [{ value: 0, label: t('inbox.settings.policy.firstResponseOff') }]
  return saved === 0 ? items : [...items, { value: saved, label: String(saved) }]
})
const releaseItems = computed(() => RELEASES.map(value => ({ value, label: t(`inbox.settings.policy.release.${value}`), description: t(`inbox.settings.policy.releaseHint.${value}`) })))
</script>

<template>
  <SharedSettingsCard id="policy" v-bind="state" :title="t('inbox.settings.policy.title')" :description="t('inbox.settings.policy.hint')" :can-edit="canEdit" @save="save" @revert="revert" @reload="reload">
    <SharedSettingRow stacked :label="t('inbox.settings.policy.visibilityLabel')" :description="t('inbox.settings.policy.visibilityDescription')" :disabled-reason="supportReason">
      <SharedOptionCards v-model="draft.visibility_policy" :options="policyItems" :label="t('inbox.settings.policy.visibilityLabel')" :disabled="locked || supportLocked" data-testid="inbox-visibility" />
    </SharedSettingRow>
    <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
      <UFormField :label="t('inbox.settings.policy.autoClose')" name="inbox-auto-close" :help="t('inbox.settings.policy.autoCloseHint')">
        <UInputNumber id="inbox-auto-close" v-model="draft.auto_close_hours" class="w-full" :min="0" :max="720" :disabled="locked" data-testid="inbox-auto-close" />
      </UFormField>
      <UFormField :label="t('inbox.settings.policy.retention')" name="inbox-retention" :help="t('inbox.settings.policy.retentionHint')">
        <UInputNumber id="inbox-retention" v-model="draft.retention_months" class="w-full" :min="1" :max="120" :disabled="locked" data-testid="inbox-retention" />
      </UFormField>
      <UFormField :label="t('inbox.settings.policy.reportRetention')" name="inbox-report-retention" :help="t('inbox.settings.policy.reportRetentionHint')">
        <UInputNumber id="inbox-report-retention" v-model="draft.report_retention_months" class="w-full" :min="12" :max="120" :disabled="locked" data-testid="inbox-report-retention" />
      </UFormField>
      <UFormField :label="t('inbox.settings.policy.firstResponse')" name="inbox-first-response" :help="automationReason ?? t('inbox.settings.policy.firstResponseHint')">
        <USelect v-if="automationLimited" id="inbox-first-response" v-model="draft.first_response_alert_minutes" class="w-full" :items="firstResponseItems" :disabled="locked" data-testid="inbox-first-response" />
        <UInputNumber v-else id="inbox-first-response" v-model="draft.first_response_alert_minutes" class="w-full" :min="0" :max="1440" :disabled="locked" data-testid="inbox-first-response" />
      </UFormField>
    </div>
    <template v-if="teamReadable">
      <SharedSettingRow stacked :label="t('inbox.settings.policy.assignmentLabel')" :description="t('inbox.settings.policy.assignmentDescription')">
        <SharedOptionCards v-model="draft.assignment_policy" :options="assignmentItems" :label="t('inbox.settings.policy.assignmentLabel')" :disabled="locked || !teamWritable" data-testid="inbox-assignment" />
      </SharedSettingRow>
      <SharedSettingRow :label="t('inbox.settings.policy.shifts')" :description="t('inbox.settings.policy.shiftsHint')">
        <USwitch v-model="draft.agent_shifts_enabled" :aria-label="t('inbox.settings.policy.shifts')" :disabled="locked || !teamWritable" data-testid="inbox-agent-shifts-enabled" />
      </SharedSettingRow>
      <SharedSettingRow stacked :label="t('inbox.settings.policy.releaseLabel')" :description="t('inbox.settings.policy.releaseDescription')">
        <SharedOptionCards v-model="draft.unavailable_release" :options="releaseItems" :label="t('inbox.settings.policy.releaseLabel')" :disabled="locked || !teamWritable" data-testid="inbox-unavailable-release" />
      </SharedSettingRow>
    </template>
  </SharedSettingsCard>
</template>
