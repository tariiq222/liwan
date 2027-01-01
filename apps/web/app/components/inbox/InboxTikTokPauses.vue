<script setup lang="ts">
import type { InboxChannel, InboxTikTokPauseState } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

// TikTok sends the welcome, the suggested questions and the chat prompts by itself. The server stops them when the TikTok
// module is switched off and restores them when it is back, and a welcome switched on by hand that TikTok did not accept
// waits here too; this only says where each one stands.
defineProps<{ channel: Pick<InboxChannel, 'tiktok_pauses'> }>()
const { t } = useI18n()

const TONE: Record<InboxTikTokPauseState, StatusTone> = { stopping: 'warning', stopped: 'neutral', restoring: 'info' }
const NAME = {
  welcome: 'inbox.automation.welcome.title',
  question: 'inbox.tiktok.shortcuts.question.title',
  prompt: 'inbox.tiktok.shortcuts.prompt.title',
} as const
</script>

<template>
  <SharedRecordSection v-if="channel.tiktok_pauses.length" variant="panel" :title="t('inbox.tiktok.pauses.title')" :description="t('inbox.tiktok.pauses.description')" data-testid="inbox-tiktok-pauses">
    <div v-for="pause in channel.tiktok_pauses" :key="pause.type" class="flex flex-col gap-2" :data-testid="`inbox-tiktok-pause-${pause.type}`">
      <SharedSettingRow :label="t(NAME[pause.type])" :description="t(`inbox.tiktok.pauses.hint.${pause.state}`)">
        <SharedStatusBadge :tone="TONE[pause.state]" :label="t(`inbox.tiktok.pauses.state.${pause.state}`)" />
      </SharedSettingRow>
      <UAlert v-if="pause.error" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('inbox.tiktok.pauses.failed')" :description="pause.error" />
    </div>
  </SharedRecordSection>
</template>
