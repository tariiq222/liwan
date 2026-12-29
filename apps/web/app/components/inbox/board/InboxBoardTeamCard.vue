<script setup lang="ts">
import type { InboxDepartment, InboxRef } from '@liwan/contracts'

// The team a rule moves a conversation to, in the corner of the rule's group. It is for the pointer: the keyboard opens
// the same settings from the rule's action and from the team list of the end step.
const props = defineProps<{
  team: InboxRef | null
  /** The team as listed, for its members. */
  listed?: InboxDepartment
}>()
const { t } = useI18n()
</script>

<template>
  <span
    class="inline-flex max-w-64 cursor-pointer items-center gap-1.5 rounded-inner border px-2 py-1 text-xs"
    :class="props.team ? 'border-primary/40 bg-primary/10 font-medium text-highlighted' : 'border-dashed border-accented text-muted'"
  >
    <SharedPersonAvatar v-if="props.listed?.members.length" :people="props.listed.members" />
    <UIcon v-else name="i-lucide-users" class="size-3.5 shrink-0" aria-hidden="true" />
    <span class="truncate">{{ props.team?.name ?? t('inboxBoard.rule.noTeam') }}</span>
  </span>
</template>
