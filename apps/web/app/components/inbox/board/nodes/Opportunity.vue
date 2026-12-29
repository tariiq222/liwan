<script setup lang="ts">
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import type { InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'
import { useChannelOpportunityMode } from '@/composables/useInboxChannelOpportunityMode'

// Whether a new conversation of the channel opens a sales opportunity by itself (the inbox bridge to CRM).
defineOptions({ inheritAttrs: false })
const props = defineProps<{ unit: InboxBoardUnit; channelId: number | null; stop: (id: string) => Record<string, unknown> }>()
const { t } = useI18n()
const setting = useChannelOpportunityMode(() => props.channelId ?? 0, true)
const mode = computed(() => setting.data.value?.opportunity_mode)
</script>

<template>
  <div v-bind="props.stop('opportunity')" class="flex w-72 flex-col gap-2" data-testid="inbox-board-opportunity">
    <InboxBoardNodeTitle :unit="{ ...props.unit, stops: [] }" :stop="props.stop" data-testid="inbox-board-opportunity-title" />
    <p v-if="setting.error.value" class="text-xs text-error" role="alert">{{ t('errors.generic') }}</p>
    <p v-else-if="mode" class="text-sm text-highlighted">{{ t(`inbox.opportunity.mode.${mode}`) }}</p>
  </div>
</template>
