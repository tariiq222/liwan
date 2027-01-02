<script setup lang="ts">
import type { InboxRef } from '@liwan/contracts'

// Who belongs to a team.
const memberIds = defineModel<number[]>({ required: true })
const props = defineProps<{ known: InboxRef[]; disabled: boolean; supportReason?: string }>()
/** The names of everybody chosen, new ones included. */
const emit = defineEmits<{ resolve: [people: InboxRef[]] }>()
const { t } = useI18n()
</script>

<template>
  <UFormField :label="t('inboxBoard.team.members')" :description="props.supportReason ?? t('inboxBoard.team.membersHint')">
    <SharedPersonPicker
      :model-value="memberIds"
      multiple
      value-key="user_id"
      :known="props.known"
      :disabled="props.disabled || props.supportReason !== undefined"
      :aria-label="t('inboxBoard.team.members')"
      data-testid="inbox-team-members"
      @update:model-value="memberIds = Array.isArray($event) ? $event : []"
      @resolve="emit('resolve', $event)"
    />
  </UFormField>
</template>
