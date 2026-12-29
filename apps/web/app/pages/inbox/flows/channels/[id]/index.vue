<script setup lang="ts">
import InboxChannelOffNotice from '@/components/inbox/InboxChannelOffNotice.vue'
import InboxFlowList from '@/components/inbox/InboxFlowList.vue'
import type { ApiError } from '@/composables/useApi'
import { useInboxChannelKindOff, useInboxWhatsAppWritable } from '@/composables/inbox/inboxFeatures'
import { useSyncInboxFlows } from '@/composables/inbox/useInboxFlows'
import { useInboxChannelRef } from '@/composables/inbox/useInboxSettings'

// The forms (WhatsApp Flows) of one channel: the list with the state Meta gave each, the sync with Meta that refreshes
// status and imports forms made in WhatsApp Manager, and a link to create one. With the WhatsApp module gone the server
// refuses the channel's reference and still lists the forms, so the list is shown under the notice.
const route = useRoute()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { can, canView } = useAccess()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const channel = useInboxChannelRef(id)
const moduleOff = useInboxChannelKindOff(() => 'whatsapp')
const refRefused = computed(() => moduleOff.value && (channel.error.value as ApiError | null)?.status === 403)
const pageError = computed(() => {
  if (id.value === null) return { status: 404 }
  return refRefused.value ? null : channel.error.value
})
const requiresMeta = computed(() => channel.data.value?.provider === 'twilio' && !channel.data.value.has_meta)
const { mutate: sync, isPending: syncing } = useSyncInboxFlows(() => id.value ?? 0)
const readable = computed(() => canView('inbox.channels.manage') || canView('inbox.flows.manage'))
const whatsappWritable = useInboxWhatsAppWritable()
const manage = computed(() => whatsappWritable.value && can('inbox.flows.manage'))
function runSync() {
  sync(undefined, {
    onSuccess: () => toast.add({ title: t('inbox.flows.synced'), color: 'success' }),
    onError: e => toast.add({ title: e instanceof Error ? e.message : t('errors.generic'), color: 'error' }),
  })
}
</script>

<template>
  <SharedRecordPage
    :title="channel.data.value ? t('inbox.flows.pageTitle', { name: channel.data.value.name }) : t('inbox.flows.title')"
    :loading="id !== null && channel.isPending.value"
    :error="pageError"
    @retry="hydrated && channel.refetch()"
  >
    <template v-if="id && channel.data.value && !requiresMeta && readable && manage" #actions>
      <UButton color="neutral" variant="outline" icon="i-lucide-refresh-cw" :loading="syncing" :disabled="!hydrated || syncing" :label="t('inbox.flows.sync')" data-testid="inbox-flows-sync" @click="runSync" />
    </template>
    <InboxChannelOffNotice kind="whatsapp" />
    <UAlert v-if="requiresMeta" color="info" variant="subtle" icon="i-lucide-info" :title="t('inbox.settings.channels.twilio.metaRequired')" />
    <InboxFlowList v-else-if="id && readable && (channel.data.value || refRefused)" :channel-id="id" />
    <SharedForbiddenState v-else-if="id && !readable" />
  </SharedRecordPage>
</template>
