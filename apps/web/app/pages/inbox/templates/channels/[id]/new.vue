<script setup lang="ts">
import InboxTemplateForm from '@/components/inbox/InboxTemplateForm.vue'
import InboxTemplateList from '@/components/inbox/InboxTemplateList.vue'
import { useInboxChannelRef } from '@/composables/inbox/useInboxSettings'
import { templatesRoute } from '@/composables/inbox/inboxTemplate'

// Create a template: the route-backed create panel over the channel's templates list. Meta reviews it after it is saved.
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const channel = useInboxChannelRef(id)
const twilio = computed(() => channel.data.value?.provider === 'twilio')
const backTo = computed(() => templatesRoute(id.value ?? 0, route.query))
const savedTo = (templateId: number) => templatesRoute(id.value ?? 0, route.query, `/${templateId}`)
</script>

<template>
  <template v-if="id">
    <SharedRecordPage :title="t('inbox.templates.title')" hide-header><InboxTemplateList :channel-id="id" /></SharedRecordPage>
    <SharedCreatePanel :title="t('inbox.templates.create')" :description="t(twilio ? 'inbox.settings.channels.twilio.templateCreateHint' : 'inbox.templates.createHint')" :back-to="backTo">
      <SharedForbiddenState v-if="!can('inbox.templates.manage')" />
      <SharedLoadingSkeleton v-else-if="channel.isPending.value" />
      <SharedPageState v-else-if="channel.error.value" :error="channel.error.value" @retry="channel.refetch()" />
      <InboxTemplateForm v-else-if="channel.data.value" :channel-id="id" :back-to="backTo" :twilio="twilio" @saved="template => navigateTo(savedTo(template.id), { replace: true })" />
    </SharedCreatePanel>
  </template>
  <SharedNotFoundState v-else />
</template>
