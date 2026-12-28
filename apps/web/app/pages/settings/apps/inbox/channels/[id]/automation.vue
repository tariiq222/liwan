<script setup lang="ts">
import InboxChannelAutomationForm from '@/components/inbox/InboxChannelAutomationForm.vue'
import InboxChannelTabs from '@/components/inbox/InboxChannelTabs.vue'
import { useInboxAutomationChannels, useInboxChannelAutomation } from '@/composables/inbox/useInboxAutomation'

// A TikTok channel's automatic messages: its welcome (which TikTok sends itself), its away message and its
// satisfaction survey, edited with TikTok's limits. The page exists for TikTok only; a WhatsApp channel edits the
// same form from the automatic-messages page of the automation area.
const route = useRoute()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const backTo = '/settings/apps/inbox#channels'
const channelQuery = useInboxAutomationChannels()
const channel = computed(() => channelQuery.data.value?.items.find(item => item.id === id.value))
const pageError = computed(() => id.value === null || (!channelQuery.isPending.value && !channel.value && !channelQuery.error.value) ? { status: 404 } : channelQuery.error.value)
const automation = useInboxChannelAutomation(id)
</script>

<template>
  <SharedRecordPage
    :title="channel?.name ?? t('inbox.channelTabs.automation')"
    :back-to="backTo"
    :back-label="t('inbox.settings.channels.title')"
    :loading="id !== null && channelQuery.isPending.value"
    :error="pageError"
    @retry="hydrated && channelQuery.refetch()"
  >
    <template v-if="channel && id">
      <InboxChannelTabs :channel-id="id" :kind="channel.kind" />
      <SharedNotFoundState
        v-if="channel.kind !== 'tiktok'"
        :back-to="`/settings/apps/inbox/channels/${id}`"
        :back-label="t('inbox.settings.channels.title')"
      />
      <template v-else>
        <SharedLoadingSkeleton v-if="!hydrated || automation.isPending.value" />
        <SharedErrorState v-else-if="automation.error.value" :error="automation.error.value" @retry="automation.refetch()" />
        <InboxChannelAutomationForm v-else-if="automation.data.value" :channel-id="id" kind="tiktok" :readonly="!can('inbox.automation.manage')" :automation="automation.data.value" />
      </template>
    </template>
  </SharedRecordPage>
</template>
