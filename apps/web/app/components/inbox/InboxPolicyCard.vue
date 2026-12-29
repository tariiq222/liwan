<script setup lang="ts">
import { InboxSettingsPatchSchema, type InboxSettings, type InboxVisibilityPolicy } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useInboxAutomationEnabled, useInboxModuleOff } from '@/composables/inbox/inboxFeatures'
import { useUpdateInboxSettings } from '@/composables/inbox/useInboxSettings'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'

// Visibility, automatic closing, retention and the first-response alert: the tenant-wide policies of the inbox. Who gets a
// conversation and the agents' shifts are steps of the auto-reply board, so this card never sends them. The server enforces the visibility policy on every read, reply, export and download; this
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

const POLICIES: readonly InboxVisibilityPolicy[] = ['assigned_only', 'department', 'all']
type PolicyDraft = Omit<InboxSettings, 'assignment_policy' | 'agent_shifts_enabled' | 'unavailable_release'>

const { draft, state, save, revert, reload } = useSettingsForm<InboxSettings, PolicyDraft>({
  source: () => props.settings,
  read: ({ assignment_policy: _assignment, agent_shifts_enabled: _shifts, unavailable_release: _release, ...own }) => own,
  save: (values) => {
    if (!InboxSettingsPatchSchema.safeParse(values).success) throw new ApiError(422, 'invalid', t('errors.generic'))
    return saveSettings(values)
  },
  reload: () => props.reloadSettings(),
})
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading)
const automationLimited = computed(() => !automationReadable.value || automationOff.value)
const automationReason = computed(() => (automationLimited.value ? t('inbox.settings.policy.automationLocked') : undefined))
const policyItems = computed(() => POLICIES.map(value => ({ value, label: t(`inbox.settings.policy.visibility.${value}`), description: t(`inbox.settings.policy.visibilityHint.${value}`) })))
const firstResponseItems = computed(() => {
  const saved = props.settings.first_response_alert_minutes
  const items = [{ value: 0, label: t('inbox.settings.policy.firstResponseOff') }]
  return saved === 0 ? items : [...items, { value: saved, label: String(saved) }]
})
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
  </SharedSettingsCard>
</template>
