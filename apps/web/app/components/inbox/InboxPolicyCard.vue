<script setup lang="ts">
import { InboxSettingsPatchSchema, type InboxSettings, type InboxVisibilityPolicy } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useInboxTeamOpen } from '@/composables/inbox/inboxFeatures'
import { useUpdateInboxSettings } from '@/composables/inbox/useInboxSettings'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'

// Visibility and retention: the tenant-wide policies of the inbox. Who gets a conversation, the agents' shifts, the
// first-response alert and automatic closing are steps of the auto-reply board, so this card never sends them. The server
// enforces the visibility policy on every read, reply, export and download; this card only chooses it. The card saves
// through the settings page's one save bar.
const props = defineProps<{ settings: InboxSettings; canEdit: boolean; reloadSettings: () => Promise<InboxSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const { mutateAsync: saveSettings } = useUpdateInboxSettings()
const POLICIES: readonly InboxVisibilityPolicy[] = ['assigned_only', 'team', 'all']
type PolicyDraft = Pick<InboxSettings, 'visibility_policy' | 'retention_months' | 'report_retention_months'>

const teamsOpen = useInboxTeamOpen()
const { me } = useMe()
/** The server's own rule for one shared box reads the policy, not the lifecycle, so a read-only tenant is told too. */
const teamsOffByPolicy = computed(() => me.value?.entitlements?.['inbox.enabled'] === true && me.value.entitlements['inbox.team'] !== true)
const { draft, state, save, revert, reload } = useSettingsForm<InboxSettings, PolicyDraft>({
  source: () => props.settings,
  read: ({ visibility_policy, retention_months, report_retention_months }) => ({ visibility_policy, retention_months, report_retention_months }),
  save: ({ visibility_policy, ...rest }, latest) => {
    // The visibility goes only when it was changed: while teams are off the stored one is not the one shown.
    const values = visibility_policy === latest.visibility_policy ? rest : { visibility_policy, ...rest }
    if (!InboxSettingsPatchSchema.safeParse(values).success) throw new ApiError(422, 'invalid', t('errors.generic'))
    return saveSettings(values)
  },
  reload: () => props.reloadSettings(),
})
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading)
/** While teams are off "team members" acts as "everyone" (one shared box), so it is not offered and a stored one shows as that. */
const visibility = computed<InboxVisibilityPolicy>({
  get: () => (!teamsOpen.value && draft.value.visibility_policy === 'team' ? 'all' : draft.value.visibility_policy),
  set: (value) => {
    const keepsStored = !teamsOpen.value && value === 'all' && props.settings.visibility_policy === 'team'
    draft.value.visibility_policy = keepsStored ? 'team' : value
  },
})
const policyItems = computed(() => POLICIES.filter(value => value !== 'team' || teamsOpen.value).map(value => ({ value, label: t(`inbox.settings.policy.visibility.${value}`), description: t(`inbox.settings.policy.visibilityHint.${value}`) })))
</script>

<template>
  <SharedSettingsCard id="policy" v-bind="state" :title="t('inbox.settings.policy.title')" :description="t('inbox.settings.policy.hint')" :can-edit="canEdit" @save="save" @revert="revert" @reload="reload">
    <SharedSettingRow stacked :label="t('inbox.settings.policy.visibilityLabel')" :description="t('inbox.settings.policy.visibilityDescription')" :disabled-reason="supportReason">
      <SharedOptionCards v-model="visibility" :options="policyItems" :label="t('inbox.settings.policy.visibilityLabel')" :disabled="locked || supportLocked" data-testid="inbox-visibility" />
    </SharedSettingRow>
    <UAlert v-if="teamsOffByPolicy && visibility === 'assigned_only'" role="status" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('inbox.settings.policy.unassignedNotice')" data-testid="inbox-unassigned-notice" />
    <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
      <UFormField :label="t('inbox.settings.policy.retention')" name="inbox-retention" :help="t('inbox.settings.policy.retentionHint')">
        <UInputNumber id="inbox-retention" v-model="draft.retention_months" class="w-full" :min="1" :max="120" :disabled="locked" data-testid="inbox-retention" />
      </UFormField>
      <UFormField :label="t('inbox.settings.policy.reportRetention')" name="inbox-report-retention" :help="t('inbox.settings.policy.reportRetentionHint')">
        <UInputNumber id="inbox-report-retention" v-model="draft.report_retention_months" class="w-full" :min="12" :max="120" :disabled="locked" data-testid="inbox-report-retention" />
      </UFormField>
    </div>
  </SharedSettingsCard>
</template>
