<script setup lang="ts">
import { openChannels } from '@/composables/inbox/useInboxBoardChannels'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'
import { useInboxProviderError } from '@/composables/inbox/inboxProviderError'
import { InboxChannelPatchSchema } from '@liwan/contracts'
import { statusTag } from '@liwan/ui/app/utils/pageHeaderTag'
import InboxChannelFailedDeliveries from '@/components/inbox/InboxChannelFailedDeliveries.vue'
import InboxTikTokTurnOff from '@/components/inbox/InboxTikTokTurnOff.vue'
import InboxTwilioWebhook from '@/components/inbox/InboxTwilioWebhook.vue'
import InboxMetaLinkFields from '@/components/inbox/InboxMetaLinkFields.vue'
import InboxChannelTabs from '@/components/inbox/InboxChannelTabs.vue'
import InboxChannelOffNotice from '@/components/inbox/InboxChannelOffNotice.vue'
import { useInboxCatalogEnabled } from '@/composables/inbox/useInboxCatalog'
import { useInboxChannelKindOff, useInboxChannelKindWritable, useInboxFlowsEnabled, useInboxTeamOpen, useInboxWhatsAppEnabled } from '@/composables/inbox/inboxFeatures'
import { channelKindLabelKey } from '@/composables/inbox/inboxChannelKind'
import { channelStatus } from '@/composables/inbox/inboxPresentation'
import { channelCanManageMeta, connectionOptionLabel, connectionPagePath, selectableAccounts } from '@/composables/inbox/inboxChannelConnection'
import { inboxTikTokErrorKey } from '@/composables/inbox/inboxTikTok'
import { SHORTCUT_AUDIT_TONE } from '@/composables/inbox/inboxTikTokShortcuts'
import {
  useDeleteInboxChannel, useInboxChannel, useInboxChannelAccounts, useInboxTeams, usePatchInboxChannel, useSyncInboxTemplates, useTestInboxChannel,
} from '@/composables/inbox/useInboxSettings'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { useSsrQuerySeed } from '@/lib/vueQuerySsr'

// Channel status and settings. The sending account stays fixed, and a Twilio channel can link a Meta management account.
const route = useRoute()
const { t, locale } = useI18n()
const { providerText } = useInboxProviderError()
const hydrated = useHydrated()
const toast = useToast()
const { can, canView } = useAccess()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const backTo = '/settings/apps/inbox#channels'
const query = useInboxChannel(id)
const channel = query.data
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
// Support may name a channel's first team, but neither change one it has nor delete that channel.
const teamLocked = computed(() => supportLocked.value && !!channel.value?.team)
const teams = useInboxTeams()
const teamsOpen = useInboxTeamOpen()
const { mutate: patch, isPending: patching } = usePatchInboxChannel(() => id.value ?? 0)
const { mutate: test, isPending: testing } = useTestInboxChannel(() => id.value ?? 0)
const { mutate: sync, isPending: syncing } = useSyncInboxTemplates(() => id.value ?? 0)
const { mutate: remove, isPending: removing } = useDeleteInboxChannel()
const readable = computed(() => canView('inbox.channels.manage'))
const manage = computed(() => can('inbox.channels.manage'))
const catalogOn = useInboxCatalogEnabled()
const whatsappOn = useInboxWhatsAppEnabled()
const flowsOn = useInboxFlowsEnabled()
// A kind whose module is off takes no connection test, so it is neither tested nor enabled; disabling stays.
const kindWritable = useInboxChannelKindWritable(() => channel.value?.kind)
// The auto-reply board, where the automatic messages are, offers no channel of an off kind or of a branch.
const gate = useInboxBoardGate()
const onBoard = computed(() => !!channel.value && openChannels(gate, [channel.value]).length > 0)
const manageTemplates = computed(() => can('inbox.templates.manage'))
const isTikTok = computed(() => channel.value?.kind === 'tiktok')
const isTwilio = computed(() => channel.value?.connection.provider === 'twilio')
const canManageMeta = computed(() => !!channel.value && channelCanManageMeta(channel.value))
// Linking a Meta account needs the WhatsApp module; a linked one may still be unlinked, which calls nobody.
const accountsQuery = useInboxChannelAccounts('whatsapp', computed(() => manage.value && isTwilio.value && kindWritable.value))
const showMetaLink = computed(() => isTwilio.value && (kindWritable.value || !!channel.value?.meta_connection))
const metaAccounts = computed(() => {
  // Where only unlinking is allowed, the linked account is the one choice: the switched-off query still holds what it read.
  const accounts = kindWritable.value ? selectableAccounts(accountsQuery.data.value?.items ?? [], 'meta') : []
  const existing = channel.value?.meta_connection
  if (existing && !accounts.some(item => item.id === existing.id)) return [...accounts, existing]
  return accounts
})
const canOpenConnection = computed(() => can('integrations.read'))
const busy = computed(() => !hydrated.value || patching.value || testing.value || syncing.value || removing.value)

const NONE = 'none'
const name = ref('')
const team = ref(NONE)
const metaConnection = ref(NONE)
const metaPhone = ref('')
const metaError = ref<{ field: string; message: string }>()
const confirmingDelete = ref(false)
watch(() => channel.value?.id, () => {
  metaError.value = undefined
})
function fillDetails(value = channel.value) {
  if (!value) return
  name.value = value.name
  team.value = value.team ? String(value.team.id) : NONE
}
function fillMetaLink() {
  metaConnection.value = savedMetaConnection.value
  metaPhone.value = savedMetaPhone.value
}
watch([() => channel.value?.id, () => channel.value?.name, () => channel.value?.team?.id], () => fillDetails(), { immediate: true })
const savedMetaConnection = computed(() => String(channel.value?.meta_connection?.id ?? NONE))
const savedMetaPhone = computed(() => channel.value?.meta_phone_number_id ?? '')
watch([() => channel.value?.id, savedMetaConnection, savedMetaPhone], fillMetaLink, { immediate: true })
// The server gets the channel after setup and no watcher runs again there: without this its form would differ from the browser's.
useSsrQuerySeed(query, (value) => {
  fillDetails(value)
  fillMetaLink()
})
watch([metaConnection, metaPhone], () => { metaError.value = undefined })
// The fields clear the number on a change of account; where only unlinking is allowed, going back restores it.
watch(metaConnection, (value) => {
  if (!kindWritable.value && value === savedMetaConnection.value) metaPhone.value = savedMetaPhone.value
})
const teamItems = computed(() => [
  { value: NONE, label: t('inbox.settings.channels.noTeam') },
  ...(teams.data.value?.items ?? []).map(item => ({ value: String(item.id), label: item.name })),
  // The stored team stays named when the list is not available.
  ...(channel.value?.team && !(teams.data.value?.items ?? []).some(item => item.id === channel.value!.team!.id)
    ? [{ value: String(channel.value.team.id), label: channel.value.team.name }]
    : []),
])
const metaDirty = computed(() => {
  if (!isTwilio.value) return false
  if (!kindWritable.value) return metaConnection.value === NONE && savedMetaConnection.value !== NONE
  return metaConnection.value !== savedMetaConnection.value || metaPhone.value.trim() !== savedMetaPhone.value
})
const detailsDirty = computed(() => !!channel.value && (metaDirty.value || name.value.trim() !== channel.value.name || team.value !== String(channel.value.team?.id ?? NONE)))
const details = computed(() => InboxChannelPatchSchema.safeParse({
  name: name.value.trim(),
  ...(!teamsOpen.value || teamLocked.value ? {} : { team_id: team.value === NONE ? null : Number(team.value) }),
  ...(metaDirty.value ? {
    meta_connection_id: metaConnection.value === NONE ? null : Number(metaConnection.value),
    meta_phone_number_id: metaConnection.value === NONE ? null : metaPhone.value.trim(),
  } : {}),
}))
const metaPhoneError = computed(() => metaError.value?.field === 'meta_phone_number_id' ? metaError.value.message
  : !details.value.success && details.value.error.issues.some(issue => issue.path[0] === 'meta_phone_number_id') && metaPhone.value
    ? t('inbox.settings.channels.invalid.meta_phone_number_id')
    : undefined)
const kindOff = useInboxChannelKindOff(() => channel.value?.kind)
const tags = computed(() => {
  if (!channel.value) return []
  const { tone, labelKey } = channelStatus(channel.value.state, kindOff.value)
  return [statusTag({ tone, label: t(labelKey) })]
})
const lastEvent = computed(() => channel.value?.last_event_at ? new Intl.DateTimeFormat(locale.value, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(channel.value.last_event_at)) : t('inbox.settings.channels.noEvents'))
const welcomeAudit = computed(() => channel.value?.tiktok_welcome_audit ?? null)
// A connection in `error`, or a TikTok grant the provider no longer accepts, is fixed on the account's own page.
const connectionNeedsAttention = computed(() => !!channel.value && (channel.value.connection.state === 'error' || channel.value.needs_reconnect))
const connectionLabel = computed(() => (channel.value ? connectionOptionLabel(channel.value.connection) : ''))
const connectionPath = computed(() => (channel.value ? connectionPagePath(channel.value.connection.id) : ''))
// Meta failures are translated when known; other providers already return a safe channel error.
const channelError = computed(() => (channel.value?.last_error ? (isTikTok.value || isTwilio.value ? channel.value.last_error : providerText(channel.value.last_error)) : ''))

function fail(e: unknown) {
  const key = inboxTikTokErrorKey(e)
  toast.add({ title: key ? t(key) : e instanceof Error ? e.message : t('errors.generic'), color: 'error' })
}
function saveDetails() {
  if (busy.value || !detailsDirty.value || !details.value.success) return
  metaError.value = undefined
  patch(details.value.data, {
    onSuccess: () => toast.add({ title: t('inbox.settings.saved'), color: 'success' }),
    onError: (error) => {
      const field = (error as { field?: string }).field
      if ((field === 'meta_connection_id' || field === 'meta_phone_number_id') && error instanceof Error) {
        metaError.value = { field, message: error.message }
        return
      }
      fail(error)
    },
  })
}
function toggleEnabled() {
  if (busy.value || !channel.value) return
  if (channel.value.state === 'disabled') runTest()
  else patch({ state: 'disabled' }, { onError: fail })
}
// A passing test connects the channel (this is also how a disabled one is enabled); a failing one says so.
function runTest() {
  test(undefined, {
    onSuccess: result => result.state === 'connected'
      ? toast.add({ title: t('inbox.settings.channels.tested'), color: 'success' })
      : toast.add({ title: t('inbox.settings.channels.testFailed'), description: result.last_error ?? undefined, color: 'error' }),
    onError: fail,
  })
}
function runSync() {
  sync(undefined, { onSuccess: () => toast.add({ title: t('inbox.settings.channels.synced'), color: 'success' }), onError: fail })
}
function confirmDelete() {
  if (!channel.value) return
  remove(channel.value.id, { onSuccess: () => navigateTo(backTo, { replace: true }), onError: fail })
}
</script>

<template>
  <SharedRecordPage
    :title="channel?.name ?? t('inbox.settings.channels.title')"
    :tags="tags"
    :back-to="backTo"
    :back-label="t('inbox.settings.channels.title')"
    :loading="id !== null && query.isPending.value"
    :error="id === null ? { status: 404 } : query.error.value"
    @retry="hydrated && query.refetch()"
  >
    <template v-if="channel && readable" #actions>
      <UButton v-if="manage && kindWritable" color="neutral" variant="outline" icon="i-lucide-plug-zap" :loading="testing" :disabled="busy" :label="t('inbox.settings.channels.test')" data-testid="inbox-channel-test" @click="runTest" />
      <UButton v-if="!isTikTok && whatsappOn" color="neutral" variant="outline" icon="i-lucide-file-text" :to="`/inbox/templates/channels/${channel?.id}`" :disabled="busy" :label="t('inbox.templates.title')" data-testid="inbox-channel-templates" />
      <UButton v-if="canManageMeta && flowsOn" color="neutral" variant="outline" icon="i-lucide-clipboard-list" :to="`/inbox/flows/channels/${channel?.id}`" :disabled="busy" :label="t('inbox.flows.title')" data-testid="inbox-channel-flows" />
      <UButton v-if="canView('inbox.automation.manage') && onBoard" color="neutral" variant="outline" icon="i-lucide-bot-message-square" :to="`/inbox/rules?channel=${channel?.id}&node=${isTikTok ? 'away' : 'welcome'}`" :disabled="busy" :label="t('inbox.automation.messages.title')" data-testid="inbox-channel-automation" />
      <UButton v-if="isTikTok && onBoard" color="neutral" variant="outline" icon="i-liwan-tiktok" :to="`/inbox/rules?channel=${channel?.id}&node=tiktok`" :disabled="busy" :label="t('inbox.tiktok.boardLink')" data-testid="inbox-channel-tiktok-board" />
      <UButton v-if="!isTikTok && whatsappOn && manageTemplates" color="neutral" variant="outline" icon="i-lucide-refresh-cw" :loading="syncing" :disabled="busy" :label="t('inbox.settings.channels.syncTemplates')" data-testid="inbox-channel-sync" @click="runSync" />
    </template>

    <template v-if="channel">
      <InboxChannelOffNotice :kind="channel.kind" />
      <InboxChannelTabs v-if="readable" :channel-id="channel.id" :kind="channel.kind" />
      <InboxChannelFailedDeliveries v-if="readable && isTikTok" :channel-id="channel.id" :readonly="!manage" />
      <UAlert v-if="channel.last_error" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('inbox.settings.channels.lastError')" :description="channelError" data-testid="inbox-channel-error" />

      <UAlert
        v-if="connectionNeedsAttention"
        role="alert"
        color="warning"
        variant="subtle"
        icon="i-lucide-plug-zap"
        :title="t('inbox.settings.channels.connectionAttention')"
        :description="channel.connection.status_message || t('inbox.settings.channels.connectionAttentionHint')"
        :actions="canOpenConnection ? [{ label: t('inbox.settings.channels.connectionOpen'), to: connectionPath, color: 'neutral', variant: 'outline' }] : undefined"
        data-testid="inbox-channel-connection-alert"
      />

      <SharedRecordSection v-if="isTikTok" variant="panel" :title="t('inbox.tiktok.details')">
        <dl class="liwan-auto-grid">
          <div>
            <dt class="text-xs text-muted">{{ t('inbox.tiktok.welcomeAudit') }}</dt>
            <dd>
              <SharedStatusBadge v-if="welcomeAudit" :tone="SHORTCUT_AUDIT_TONE[welcomeAudit]" :label="t(`inbox.tiktok.audit.${welcomeAudit}`)" data-testid="inbox-tiktok-welcome-audit" />
              <span v-else class="text-sm text-muted">{{ t('inbox.tiktok.noWelcomeAudit') }}</span>
            </dd>
          </div>
        </dl>
      </SharedRecordSection>

      <InboxTikTokTurnOff v-if="isTikTok" :channel="channel" />

      <form v-if="manage" @submit.prevent="saveDetails">
        <SharedUnsavedChanges :dirty="detailsDirty && !patching" />
        <SharedRecordSection variant="panel" :title="t('inbox.settings.channels.details')">
          <div class="flex flex-col gap-4">
            <UFormField :label="t('inbox.settings.name')" required>
              <UInput v-model="name" class="w-full" maxlength="128" :disabled="busy" data-testid="inbox-channel-edit-name" />
            </UFormField>
            <UFormField v-if="teamsOpen" :label="t('inbox.settings.channels.team')" :description="teamLocked ? supportReason : t('inbox.settings.channels.teamHint')">
              <USelect v-model="team" :items="teamItems" class="w-full" :disabled="busy || teamLocked" data-testid="inbox-channel-edit-team" />
            </UFormField>
            <template v-if="showMetaLink">
              <SharedLoadingSkeleton v-if="accountsQuery.isLoading.value" />
              <SharedPageState v-else-if="accountsQuery.error.value" :error="accountsQuery.error.value" @retry="accountsQuery.refetch()" />
              <InboxMetaLinkFields v-else v-model:connection="metaConnection" v-model:phone="metaPhone" :accounts="metaAccounts"
                :disabled="busy" :can-open-integrations="canOpenConnection" :unlink-only="!kindWritable"
                :connection-error="metaError?.field === 'meta_connection_id' ? metaError.message : undefined" :phone-error="metaPhoneError" />
            </template>
            <div class="flex justify-end">
              <UButton type="submit" :disabled="busy || !detailsDirty || !details.success" :loading="patching" :label="t('app.save')" />
            </div>
          </div>
        </SharedRecordSection>
      </form>

      <InboxTwilioWebhook v-if="readable && isTwilio" :url="channel.twilio_webhook_url ?? null" />
      <InboxChannelCommerceSection v-if="canManageMeta && catalogOn && readable && (canView('inbox.catalog.manage') || canView('inbox.conversations.reply'))" :channel-id="channel.id" :manage="can('inbox.catalog.manage')" />

      <SharedRecordSection v-if="manage" variant="panel" :title="t('inbox.settings.channels.dangerTitle')">
        <div class="flex flex-col gap-3">
          <div v-if="channel.state !== 'disabled' || kindWritable" class="flex flex-wrap items-center justify-between gap-3">
            <p class="min-w-0 flex-1 text-sm text-muted">{{ channel.state === 'disabled' ? t('inbox.settings.channels.enableHint') : t('inbox.settings.channels.disableHint') }}</p>
            <UButton type="button" color="neutral" variant="outline" :disabled="busy" :label="channel.state === 'disabled' ? t('inbox.settings.channels.enable') : t('inbox.settings.channels.disable')" data-testid="inbox-channel-toggle" @click="toggleEnabled" />
          </div>
          <div class="flex flex-wrap items-center justify-between gap-3">
            <p class="min-w-0 flex-1 text-sm text-muted">{{ teamLocked ? supportReason : t('inbox.settings.channels.deleteHint') }}</p>
            <UButton type="button" color="error" variant="outline" :disabled="busy || confirmingDelete || teamLocked" :label="t('inbox.settings.channels.delete')" data-testid="inbox-channel-delete" @click="confirmingDelete = true" />
          </div>
          <SharedInlineConfirm
            v-if="confirmingDelete"
            :title="t('inbox.settings.channels.deleteTitle', { name: channel.name })"
            :description="t('inbox.settings.channels.deleteDescription')"
            :confirm-label="t('inbox.settings.channels.delete')"
            :pending="removing"
            @confirm="confirmDelete"
            @cancel="confirmingDelete = false"
          />
        </div>
      </SharedRecordSection>
    </template>

    <template v-if="channel" #aside>
      <SharedPropertiesPanel :title="t('inbox.settings.channels.status')">
        <SharedPropertyRow :label="t('inbox.settings.channels.kind')" :value="t(channelKindLabelKey(channel.kind))" />
        <SharedPropertyRow v-if="!isTikTok" :label="t(isTwilio ? 'inbox.settings.channels.twilio.phone' : 'inbox.settings.channels.phoneNumberId')"><bdi dir="ltr">{{ channel.phone_number_id }}</bdi></SharedPropertyRow>
        <SharedPropertyRow v-if="!isTikTok" :label="t('inbox.settings.channels.provider')" :value="t(`integrations.provider.${channel.connection.provider}`)" />
        <SharedPropertyRow :label="t('inbox.settings.channels.connection')">
          <NuxtLink v-if="canOpenConnection" :to="connectionPath" class="text-primary hover:underline" data-testid="inbox-channel-connection-link"><bdi dir="auto">{{ connectionLabel }}</bdi></NuxtLink>
          <bdi v-else dir="auto">{{ connectionLabel }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="teamsOpen" :label="t('inbox.settings.channels.team')" :value="channel.team?.name ?? t('inbox.settings.channels.noTeam')" />
        <SharedPropertyRow :label="t('inbox.settings.channels.lastEvent')" :value="lastEvent" />
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
</template>
