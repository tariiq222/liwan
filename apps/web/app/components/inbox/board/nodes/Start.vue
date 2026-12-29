<script setup lang="ts">
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import { inboxModuleOpen, type InboxBoardChannel, type InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'
import { CHANNEL_KIND_ICON } from '@/composables/inbox/inboxChannelKind'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'

// Where the journey starts: the picked channel and the team its new conversations belong to.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ unit: InboxBoardUnit; channel: InboxBoardChannel | null; stop: (id: string) => Record<string, unknown> }>()
const { t } = useI18n()
const { features } = useInboxBoardGate()
const showsTeam = computed(() => inboxModuleOpen(features, 'inbox.team') && props.channel?.department !== undefined)
</script>

<template>
  <div v-bind="props.stop('start')" class="flex w-72 flex-col gap-2" data-testid="inbox-board-start">
    <InboxBoardNodeTitle :unit="{ ...props.unit, stops: [] }" :stop="props.stop" data-testid="inbox-board-start-title" />
    <div v-if="props.channel" class="flex flex-col gap-1 text-sm text-highlighted">
      <p class="flex items-center gap-2">
        <UIcon :name="CHANNEL_KIND_ICON[props.channel.kind]" class="size-4 shrink-0 text-muted" aria-hidden="true" />
        <span class="min-w-0 wrap-anywhere">{{ props.channel.name }}</span>
      </p>
      <p v-if="showsTeam" class="flex items-center gap-2">
        <UIcon name="i-lucide-users" class="size-4 shrink-0 text-muted" aria-hidden="true" />
        <span class="min-w-0 wrap-anywhere">{{ props.channel.department?.name ?? t('inboxBoard.rule.noTeam') }}</span>
      </p>
    </div>
  </div>
</template>
