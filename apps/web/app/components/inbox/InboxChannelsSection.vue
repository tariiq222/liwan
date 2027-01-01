<script setup lang="ts">
import InboxChannelOffNotice from '@/components/inbox/InboxChannelOffNotice.vue'
import type { InboxChannel, InboxChannelWork } from '@liwan/contracts'
import { channelCanManageMeta } from '@/composables/inbox/inboxChannelConnection'
import { CHANNEL_KIND_ICON, channelKindLabelKey } from '@/composables/inbox/inboxChannelKind'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'
import { useInboxAnyKindWritable, useInboxChannelKindOff, useInboxFlowsEnabled, useInboxTeamOpen, useInboxWhatsAppEnabled } from '@/composables/inbox/inboxFeatures'
import { channelStatus } from '@/composables/inbox/inboxPresentation'
import { openChannels } from '@/composables/inbox/useInboxBoardChannels'
import { useInboxChannels, useInboxChannelWork } from '@/composables/inbox/useInboxSettings'

// The channels, one row each by kind: a WhatsApp number or a TikTok account. A channel opens its own page (status, name,
// team); adding one, of either kind, is the route-backed create panel at /settings/apps/inbox/channels/new on an
// account already connected at /settings/integrations.
// A templates, forms or automation manager has no channel administration: the same card gives them the channels they
// may work on and the entry to their own section, never the channel page, its secrets or its connect buttons.
const { t } = useI18n()
const hydrated = useHydrated()
const gate = useInboxBoardGate()
/** The auto-reply board, where a channel's automatic messages are, offers no channel of an off kind or of a branch. */
const onBoard = (channel: InboxChannelWork) => openChannels(gate, [channel]).length > 0
const { can, canView } = useAccess()
const administers = computed(() => canView('inbox.channels.manage'))
const whatsappOn = useInboxWhatsAppEnabled()
const flowsOn = useInboxFlowsEnabled()
const connectable = useInboxAnyKindWritable()
const teamsOpen = useInboxTeamOpen()
const admin = useInboxChannels(computed(() => administers.value))
const work = useInboxChannelWork(computed(() => !administers.value))
// A reference row is offered only when the viewer can do one of its actions; a templates manager never sees a TikTok
// row it cannot open, and automation alone opens both kinds.
const workable = (channel: InboxChannelWork) => canView('inbox.automation.manage')
  || (channel.kind === 'whatsapp' && ((whatsappOn.value && canView('inbox.templates.manage')) || (channelCanManageMeta(channel) && flowsOn.value && canView('inbox.flows.manage'))))
const adminRows = computed(() => (administers.value ? admin.data.value?.items ?? [] : []))
const workRows = computed(() => (administers.value ? [] : (work.data.value?.items ?? []).filter(workable)))
const hasRows = computed(() => adminRows.value.length > 0 || workRows.value.length > 0)
const isLoading = computed(() => (administers.value ? admin.isLoading.value : work.isLoading.value))
const error = computed(() => (administers.value ? admin.error.value : work.error.value))
const refetch = () => (administers.value ? admin.refetch() : work.refetch())
const kindOff = { whatsapp: useInboxChannelKindOff(() => 'whatsapp'), tiktok: useInboxChannelKindOff(() => 'tiktok') }
const listedKinds = computed(() => [...new Set([...adminRows.value, ...workRows.value].map(channel => channel.kind))])
const status = (channel: InboxChannel) => channelStatus(channel.state, kindOff[channel.kind].value)
</script>

<template>
  <SharedRecordSection id="channels" variant="list" class="liwan-settings-anchor" :title="t('inbox.settings.channels.title')" :description="administers ? t('inbox.settings.channels.hint') : t('inbox.settings.channels.workHint')">
    <template #actions>
      <UButton v-if="can('inbox.channels.manage') && connectable" to="/settings/apps/inbox/channels/new" icon="i-lucide-plus" :disabled="!hydrated" :label="t('inbox.settings.channels.connect')" data-testid="inbox-channel-connect" />
    </template>
    <SharedLoadingSkeleton v-if="isLoading" class="m-4" />
    <SharedPageState v-else-if="error" class="m-4" :error="error" @retry="refetch()" />
    <p v-else-if="!hasRows" class="px-(--liwan-card-pad) py-4 text-sm text-muted">{{ administers ? t('inbox.settings.channels.empty') : t('inbox.settings.channels.workEmpty') }}</p>
    <template v-else>
      <InboxChannelOffNotice v-for="kind in listedKinds" :key="kind" :kind="kind" class="m-4" />
      <NuxtLink
        v-for="channel in adminRows"
        :key="`admin-${channel.id}`"
        :to="`/settings/apps/inbox/channels/${channel.id}`"
        class="flex flex-wrap items-center justify-between gap-3 px-(--liwan-card-pad) py-3 text-start transition-colors hover:bg-(--liwan-row-hover) focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary motion-reduce:transition-none"
        :data-testid="`inbox-channel-${channel.id}`"
      >
        <span class="flex min-w-0 items-center gap-3">
          <span class="flex size-9 shrink-0 items-center justify-center rounded-tile bg-primary/10 text-primary"><UIcon :name="CHANNEL_KIND_ICON[channel.kind]" class="size-5" aria-hidden="true" /></span>
          <span class="min-w-0">
            <span class="block truncate text-sm font-medium text-highlighted">{{ channel.name }}</span>
            <span class="block truncate text-xs text-muted">
              {{ t(channelKindLabelKey(channel.kind)) }} ·
              <bdi v-if="channel.kind === 'tiktok' && channel.connection.label" dir="ltr">@{{ channel.connection.label }}</bdi>
              <bdi v-else-if="channel.phone_number_id" dir="ltr">{{ channel.phone_number_id }}</bdi>
              <template v-if="channel.kind === 'whatsapp'"> · {{ t(`integrations.provider.${channel.connection.provider}`) }}</template>
              <template v-if="teamsOpen && channel.team"> · {{ channel.team.name }}</template>
            </span>
          </span>
        </span>
        <span class="flex items-center gap-2">
          <SharedStatusBadge :tone="status(channel).tone" :label="t(status(channel).labelKey)" />
          <UIcon name="i-lucide-chevron-right" class="size-4 text-muted rtl:rotate-180" aria-hidden="true" />
        </span>
      </NuxtLink>
      <div v-for="channel in workRows" :key="`work-${channel.id}`" class="flex flex-wrap items-center justify-between gap-3 px-(--liwan-card-pad) py-3" :data-testid="`inbox-work-channel-${channel.id}`">
        <span class="flex min-w-0 items-center gap-3">
          <span class="flex size-9 shrink-0 items-center justify-center rounded-tile bg-primary/10 text-primary"><UIcon :name="CHANNEL_KIND_ICON[channel.kind]" class="size-5" aria-hidden="true" /></span>
          <span class="min-w-0">
            <span class="block truncate text-sm font-medium text-highlighted">{{ channel.name }}</span>
            <span class="block truncate text-xs text-muted">
              {{ t(channelKindLabelKey(channel.kind)) }}<template v-if="teamsOpen && channel.team"> · {{ channel.team.name }}</template>
            </span>
          </span>
        </span>
        <span class="flex flex-wrap items-center gap-2">
          <UButton v-if="channel.kind === 'whatsapp' && whatsappOn && canView('inbox.templates.manage')" size="sm" color="neutral" variant="outline" icon="i-lucide-file-text" :to="`/inbox/templates/channels/${channel.id}`" :label="t('inbox.templates.title')" :data-testid="`inbox-work-templates-${channel.id}`" />
          <UButton v-if="channelCanManageMeta(channel) && flowsOn && canView('inbox.flows.manage')" size="sm" color="neutral" variant="outline" icon="i-lucide-clipboard-list" :to="`/inbox/flows/channels/${channel.id}`" :label="t('inbox.flows.title')" :data-testid="`inbox-work-flows-${channel.id}`" />
          <UButton v-if="canView('inbox.automation.manage') && onBoard(channel)" size="sm" color="neutral" variant="outline" icon="i-lucide-bot-message-square" :to="`/inbox/rules?channel=${channel.id}&node=${channel.kind === 'tiktok' ? 'away' : 'welcome'}`" :label="t('inbox.automation.messages.title')" :data-testid="`inbox-work-automation-${channel.id}`" />
        </span>
      </div>
    </template>
  </SharedRecordSection>
</template>
