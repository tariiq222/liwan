<script setup lang="ts">
import { INBOX_AWAY_STEP, INBOX_HOURS_STEP, INBOX_TEAMS_STEP } from '@/utils/inboxBoardLinks'
import InboxCampaignSettingsCard from '@/components/inbox/campaigns/InboxCampaignSettingsCard.vue'
import InboxAgentsSection from '@/components/inbox/InboxAgentsSection.vue'
import InboxChannelsSection from '@/components/inbox/InboxChannelsSection.vue'
import InboxPolicyCard from '@/components/inbox/InboxPolicyCard.vue'
import InboxPresets from '@/components/inbox/InboxPresets.vue'
import InboxTagsSection from '@/components/inbox/InboxTagsSection.vue'
import { useInboxCampaignSettings, useInboxCampaignsEnabled } from '@/composables/inbox/useInboxCampaigns'
import { useInboxSettings } from '@/composables/inbox/useInboxSettings'

// The inbox application's settings under the customer-support domain: domain tabs switch between Customer Messages and
// Helpdesk when both are visible; inside inbox, presets sit above the pill/underline tab strip (hidden tabs stay
// mounted via v-show so unsaved drafts survive tab switches). Channels open their create panel over this page
// while their detail routes render as sub-pages. Teams, working hours and automatic messages are board steps.
const route = useRoute()
const { t } = useI18n()
const domain = useSettingsDomain('customer-support')
const { parts, shows, tabItems, activeTab } = useSettingsPage('inbox')
const { can } = useAccess()
const domainTabs = computed(() => domain.buildTabs([
  {
    id: 'inbox',
    labelKey: 'settings.domains.customer-support.tabs.inbox',
    to: domain.pageTarget('inbox') ?? '/settings/apps/inbox',
    visible: domain.hasPage('inbox'),
    active: true,
  },
  {
    id: 'helpdesk',
    labelKey: 'settings.domains.customer-support.tabs.helpdesk',
    to: domain.pageTarget('helpdesk') ?? '/settings/apps/helpdesk',
    visible: domain.hasPage('helpdesk'),
    active: false,
  },
]))
const campaignsOn = useInboxCampaignsEnabled()
const policy = useInboxSettings(() => shows('policy'))
const campaigns = useInboxCampaignSettings(() => shows('campaigns') && campaignsOn.value)
async function reload<T>(query: { refetch: () => Promise<{ data?: T; isError: boolean; error: unknown }> }): Promise<T> {
  const result = await query.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
const normalizedPath = computed(() => route.path.replace(/\/+$/, '') || '/')
const isSubPage = computed(() => /^\/settings\/apps\/inbox\/channels\/(?!new$)[^/]+(?:\/|$)/.test(normalizedPath.value))
</script>

<template>
  <NuxtPage v-if="isSubPage" />
  <template v-else>
    <SharedSettingsPage>
      <SharedPageHeader
        :title="domain.title.value || t('inbox.title')"
        :description="domainTabs.length ? domain.description.value : undefined"
      />
      <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
      <template v-else>
        <SharedRouteTabs
          v-if="domainTabs.length"
          :items="domainTabs"
          :ariaLabel="domain.title.value || t('settings.domains.customer-support.title')"
        />
        <div class="grid gap-(--liwan-gap-card)" data-testid="inbox-settings">
          <InboxPresets v-if="shows('presets')" />
          <SharedRouteTabs
            v-if="tabItems.length"
            :variant="domainTabs.length ? 'pill' : 'underline'"
            :items="tabItems"
            :ariaLabel="t('inbox.settings.groups.label')"
          />
          <div v-show="activeTab === 'basics'" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-basics">
            <SharedPageState v-if="shows('policy')" :loading="policy.isLoading.value" :error="policy.data.value ? null : policy.error.value" @retry="policy.refetch">
              <InboxPolicyCard v-if="policy.data.value" :settings="policy.data.value" :can-edit="can('inbox.settings.manage')" :reload-settings="() => reload(policy)" />
            </SharedPageState>
            <SharedSettingsNavList v-if="shows('departments')">
              <SharedSettingsNavRow
                id="departments"
                class="liwan-settings-anchor"
                :to="INBOX_TEAMS_STEP"
                icon="i-lucide-users"
                tint="teal"
                :label="t('inbox.settings.departments.title')"
                :summary="t('inbox.settings.departments.hint')"
                test-id="inbox-departments-row"
              />
            </SharedSettingsNavList>
            <InboxAgentsSection v-if="shows('agents')" />
            <InboxTagsSection v-if="shows('tags')" />
          </div>
          <div v-show="activeTab === 'replies'" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-replies">
            <SharedSettingsNavList v-if="shows('working-hours') || shows('auto-messages')">
              <SharedSettingsNavRow
                v-if="shows('working-hours')"
                id="working-hours"
                class="liwan-settings-anchor"
                :to="INBOX_HOURS_STEP"
                icon="i-lucide-clock"
                tint="teal"
                :label="t('inbox.automation.hours.title')"
                :summary="t('inbox.automation.hours.hint')"
                test-id="inbox-working-hours-row"
              />
              <SharedSettingsNavRow
                v-if="shows('auto-messages')"
                id="auto-messages"
                class="liwan-settings-anchor"
                :to="INBOX_AWAY_STEP"
                icon="i-lucide-bot-message-square"
                tint="teal"
                :label="t('inbox.automation.messages.title')"
                :summary="t('inbox.automation.messages.hint')"
                test-id="inbox-auto-messages-row"
              />
            </SharedSettingsNavList>
            <SharedPageState v-if="shows('campaigns') && campaignsOn" :loading="campaigns.isLoading.value" :error="campaigns.data.value ? null : campaigns.error.value" @retry="campaigns.refetch">
              <InboxCampaignSettingsCard v-if="campaigns.data.value" :settings="campaigns.data.value" :can-edit="can('inbox.campaigns.manage')" :reload-settings="() => reload(campaigns)" />
            </SharedPageState>
          </div>
          <div v-show="activeTab === 'channels'" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-channels">
            <InboxChannelsSection v-if="shows('channels')" />
          </div>
        </div>
      </template>
    </SharedSettingsPage>
    <NuxtPage />
  </template>
</template>
