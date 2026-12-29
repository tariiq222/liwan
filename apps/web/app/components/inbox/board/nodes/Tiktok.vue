<script setup lang="ts">
import { INBOX_TIKTOK_LIMITS } from '@liwan/contracts'
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import { ruleReplyPreview } from '@/composables/inbox/inboxAutomation'
import { inboxModuleOpen, type InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'
import { useInboxTikTokShortcuts } from '@/composables/inbox/inboxTikTok'
import { useInboxChannelAutomation } from '@/composables/inbox/useInboxAutomation'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'

// What TikTok itself shows when a chat opens: the welcome, the suggested questions and the chat prompts. Each is named
// to the user who may read it.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ unit: InboxBoardUnit; channelId: number | null; stop: (id: string) => Record<string, unknown> }>()
const { t } = useI18n()
const { features, can } = useInboxBoardGate()
const channels = computed(() => can('inbox.channels.manage'))
const messages = computed(() => inboxModuleOpen(features, 'inbox.automation') && can('inbox.automation.manage'))
const shortcuts = useInboxTikTokShortcuts(() => (channels.value ? props.channelId : null))
const automation = useInboxChannelAutomation(() => (messages.value ? props.channelId : null))

const welcome = computed(() => automation.data.value?.welcome)
const preview = computed(() => (welcome.value?.content ? ruleReplyPreview(welcome.value.content).text : ''))
const counts = computed(() => {
  const items = shortcuts.data.value?.items
  if (!items) return []
  return ([['question', INBOX_TIKTOK_LIMITS.questions], ['prompt', INBOX_TIKTOK_LIMITS.prompts]] as const).map(([kind, max]) => ({
    kind, count: items.filter(item => item.kind === kind).length, max,
  }))
})
</script>

<template>
  <div v-bind="props.stop('tiktok')" class="flex w-72 flex-col gap-2" data-testid="inbox-board-tiktok">
    <InboxBoardNodeTitle :unit="{ ...props.unit, stops: [] }" :stop="props.stop" data-testid="inbox-board-tiktok-title" />
    <p v-if="shortcuts.error.value || automation.error.value" class="text-xs text-error" role="alert">{{ t('errors.generic') }}</p>
    <template v-if="welcome">
      <p class="text-xs text-muted">{{ t('inbox.automation.welcome.title') }}: {{ t(welcome.enabled ? 'inboxBoard.hours.on' : 'inboxBoard.hours.off') }}</p>
      <p v-if="preview" class="line-clamp-2 text-sm wrap-anywhere text-highlighted">{{ preview }}</p>
    </template>
    <p v-for="line in counts" :key="line.kind" class="text-xs text-muted">
      {{ t(`inbox.tiktok.shortcuts.${line.kind}.title`) }}: <bdi dir="ltr">{{ line.count }}/{{ line.max }}</bdi>
    </p>
  </div>
</template>
