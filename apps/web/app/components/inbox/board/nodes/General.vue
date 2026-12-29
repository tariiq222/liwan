<script setup lang="ts">
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import { inboxModuleOpen, readsTeamMembers, type InboxBoardChannel, type InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'
import { useInboxDepartments } from '@/composables/inbox/useInboxSettings'

// Where a conversation is when no rule moved it: the channel's team, which names the step, with its members; or the
// general inbox.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ unit: InboxBoardUnit; channel: InboxBoardChannel | null; stop: (id: string) => Record<string, unknown> }>()
const { t } = useI18n()
const gate = useInboxBoardGate()
const teamsOpen = computed(() => inboxModuleOpen(gate.features, 'inbox.team'))
const teams = useInboxDepartments(teamsOpen)
const team = computed(() => (teamsOpen.value ? teams.data.value?.items.find(({ id }) => id === props.channel?.department?.id) : undefined))
</script>

<template>
  <div v-bind="props.stop('general')" class="flex w-72 flex-col gap-2" data-testid="inbox-board-general">
    <InboxBoardNodeTitle :unit="{ ...props.unit, stops: [] }" :stop="props.stop" data-testid="inbox-board-general-title" />
    <template v-if="team && readsTeamMembers(gate)">
      <SharedPersonAvatar v-if="team.members.length" :people="team.members" :max="5" />
      <p v-else class="text-xs text-muted">{{ t('inboxBoard.team.noMembers') }}</p>
    </template>
  </div>
</template>
