<script setup lang="ts">
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import type { InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'
import { useInboxChannelAutomation } from '@/composables/inbox/useInboxAutomation'

// The satisfaction survey: whether it is sent, its question and the three answers.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ unit: InboxBoardUnit; channelId: number | null; stop: (id: string) => Record<string, unknown> }>()
const { t } = useI18n()
const automation = useInboxChannelAutomation(() => props.channelId)
const survey = computed(() => automation.data.value?.csat)
</script>

<template>
  <div v-bind="props.stop('survey')" class="flex w-72 flex-col gap-2" data-testid="inbox-board-survey">
    <InboxBoardNodeTitle :unit="{ ...props.unit, stops: [] }" :stop="props.stop" data-testid="inbox-board-survey-title" />
    <p v-if="automation.error.value" class="text-xs text-error" role="alert">{{ t('errors.generic') }}</p>
    <template v-else-if="survey">
      <p v-if="!survey.enabled" class="text-xs text-muted">{{ t('inboxBoard.hours.off') }}</p>
      <template v-else>
        <p class="line-clamp-3 text-sm wrap-anywhere text-highlighted">{{ survey.question }}</p>
        <ul class="flex flex-wrap gap-1">
          <li v-for="score in ['good', 'neutral', 'bad'] as const" :key="score" class="max-w-full rounded-inner bg-elevated px-1.5 py-0.5 text-xs wrap-anywhere text-toned">{{ survey[score] }}</li>
        </ul>
      </template>
    </template>
  </div>
</template>
