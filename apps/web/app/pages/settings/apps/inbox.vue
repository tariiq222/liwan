<script setup lang="ts">
import InboxCampaignSettingsCard from '@/components/inbox/campaigns/InboxCampaignSettingsCard.vue'
import InboxAgentsSection from '@/components/inbox/InboxAgentsSection.vue'
import InboxAutoMessagesSection from '@/components/inbox/InboxAutoMessagesSection.vue'
import InboxChannelsSection from '@/components/inbox/InboxChannelsSection.vue'
import InboxDepartmentsSection from '@/components/inbox/InboxDepartmentsSection.vue'
import InboxPolicyCard from '@/components/inbox/InboxPolicyCard.vue'
import InboxPresets from '@/components/inbox/InboxPresets.vue'
import InboxTagsSection from '@/components/inbox/InboxTagsSection.vue'
import { useInboxCampaignSettings, useInboxCampaignsEnabled } from '@/composables/inbox/useInboxCampaigns'
import { useInboxSettings } from '@/composables/inbox/useInboxSettings'

// The inbox application's settings under Settings > Applications: the presets, then one tab per manifest group (hidden
// tabs stay mounted, so a draft survives a tab switch). A card shows only when the user holds its capability
// (useSettingsPage). The policy and campaign cards are value cards: each saves only its own fields through the page's one
// save bar, and their draft survives a tab switch because hidden tabs stay mounted (v-show). Channels and departments
// open their create panels over this page while their detail/edit routes, working hours and a channel's automatic
// messages render as sub-pages.
const route = useRoute()
const { t } = useI18n()
const { parts, shows, tabItems, activeTab } = useSettingsPage('inbox')
const { can } = useAccess()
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
const isSubPage = computed(() => /^\/settings\/apps\/inbox\/(?:channels\/(?!new$)[^/]+|departments\/(?!new$)[^/]+|auto-messages|working-hours)(?:\/|$)/.test(normalizedPath.value))
</script>

<template>
  <NuxtPage v-if="isSubPage" />
  <template v-else>
    <SharedSettingsPage>
      <SharedPageHeader :title="t('inbox.title')" />
      <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
      <template v-else>
        <div class="grid gap-(--liwan-gap-card)" data-testid="inbox-settings">
          <InboxPresets v-if="shows('presets')" />
          <SharedRouteTabs :items="tabItems" :ariaLabel="t('inbox.settings.groups.label')" />
          <div v-show="activeTab === 'basics'" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-basics">
            <SharedPageState v-if="shows('policy')" :loading="policy.isLoading.value" :error="policy.data.value ? null : policy.error.value" @retry="policy.refetch">
              <InboxPolicyCard v-if="policy.data.value" :settings="policy.data.value" :can-edit="can('inbox.settings.manage')" :reload-settings="() => reload(policy)" />
            </SharedPageState>
            <InboxDepartmentsSection v-if="shows('departments')" :company-policy="policy.data.value?.assignment_policy" />
            <InboxAgentsSection v-if="shows('agents')" />
            <InboxTagsSection v-if="shows('tags')" />
          </div>
          <div v-show="activeTab === 'replies'" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-replies">
            <InboxAutoMessagesSection v-if="shows('auto-messages')" />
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
