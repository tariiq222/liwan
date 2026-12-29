<script setup lang="ts">
import InboxBusinessProfileForm from '@/components/inbox/InboxBusinessProfileForm.vue'
import InboxChannelOffNotice from '@/components/inbox/InboxChannelOffNotice.vue'
import InboxChannelTabs from '@/components/inbox/InboxChannelTabs.vue'
import { useInboxBusinessProfile } from '@/composables/inbox/useInboxChannelHealth'
import { useInboxChannel } from '@/composables/inbox/useInboxSettings'
import { useInboxChannelKindOff, useInboxWhatsAppWritable } from '@/composables/inbox/inboxFeatures'

// The WhatsApp business profile of one channel, read from Meta each time the page opens (LiwanOS keeps no copy). The Meta
// app id a picture upload needs belongs to the connected account and comes with the channel's connection. With the
// WhatsApp module off the server asks Meta nothing, so the page says so instead.
const route = useRoute()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const whatsappWritable = useInboxWhatsAppWritable()
const moduleOff = useInboxChannelKindOff(() => 'whatsapp')
const manage = computed(() => whatsappWritable.value && can('inbox.channels.manage'))
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const channelQuery = useInboxChannel(id)
const channel = channelQuery.data
const whatsapp = computed(() => channel.value?.kind === 'whatsapp')
const pageError = computed(() => id.value === null || (channel.value && !whatsapp.value) ? { status: 404 } : channelQuery.error.value)
const isTwilio = computed(() => channel.value?.connection.provider === 'twilio')
const pictureConnection = computed(() => isTwilio.value ? (channel.value?.meta_connection?.state === 'connected' ? channel.value.meta_connection : null) : channel.value?.connection)
const profile = useInboxBusinessProfile(id, computed(() => hydrated.value && !moduleOff.value && channel.value?.kind === 'whatsapp'))
const backTo = '/settings/apps/inbox#channels'
</script>

<template>
  <SharedRecordPage
    :title="channel?.name ?? t('inbox.profile.title')"
    :back-to="backTo"
    :back-label="t('inbox.settings.channels.title')"
    :loading="id !== null && channelQuery.isPending.value"
    :error="pageError"
    @retry="hydrated && channelQuery.refetch()"
  >
    <template v-if="channel && id && whatsapp">
      <InboxChannelTabs :channel-id="id" :kind="channel.kind" />
      <InboxChannelOffNotice v-if="moduleOff" kind="whatsapp" />
      <SharedLoadingSkeleton v-else-if="!hydrated || profile.isPending.value" />
      <SharedErrorState v-else-if="profile.error.value" :error="profile.error.value" :title="profile.error.value instanceof Error && profile.error.value.message ? profile.error.value.message : t('inbox.profile.loadError')" data-testid="inbox-profile-error" @retry="profile.refetch()" />
      <InboxBusinessProfileForm v-else-if="profile.data.value" :channel-id="id" :channel-name="channel.name" :connection-id="pictureConnection?.id" :app-id="pictureConnection?.app_id ?? null" :profile="profile.data.value" :readonly="!manage" />
    </template>
  </SharedRecordPage>
</template>
