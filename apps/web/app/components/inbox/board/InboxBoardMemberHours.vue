<script setup lang="ts">
import type { InboxRef } from '@liwan/contracts'
import InboxWorkingHoursEditor from '@/components/inbox/InboxWorkingHoursEditor.vue'
import { agentShiftDraft, agentShiftEdited, useInboxAgentShifts, type AgentShiftDraft } from '@/composables/inbox/useInboxAgentShifts'

// The hours of each member: one switch for the whole company, then the weekly shift of the member that is opened. A shift
// belongs to the person and not to the team; it only decides when automatic distribution may pick them.
const enabled = defineModel<boolean>('enabled', { required: true })
/** The shifts opened so far, by user, so that an edit survives opening another member. */
const shifts = defineModel<Record<number, AgentShiftDraft>>('shifts', { required: true })
const props = defineProps<{ members: InboxRef[]; disabled: boolean }>()
const { t } = useI18n()
const hydrated = useHydrated()

const opened = ref<number | null>(null)
const query = useInboxAgentShifts(opened)
const shown = computed(() => (opened.value === null ? undefined : shifts.value[opened.value]))
watch([opened, query.data], ([userId, stored]) => {
  if (userId === null || !stored || (shown.value && agentShiftEdited(shown.value))) return
  shifts.value = { ...shifts.value, [userId]: agentShiftDraft(stored) }
}, { immediate: true })
/** Only a member who may reply gets conversations; the server knows no shift of another. */
const cannotReply = computed(() => (query.error.value as { status?: number } | null)?.status === 404)
</script>

<template>
  <div class="flex flex-col gap-3">
    <SharedSettingRow :label="t('inboxBoard.team.memberHours')" :description="t('inboxBoard.team.memberHoursHint')">
      <USwitch v-model="enabled" :aria-label="t('inboxBoard.team.memberHours')" :disabled="props.disabled" data-testid="inbox-team-member-hours" />
    </SharedSettingRow>
    <template v-if="enabled">
      <p v-if="!props.members.length" class="text-sm text-muted">{{ t('inboxBoard.team.noMembers') }}</p>
      <ul v-else class="flex flex-col divide-y divide-default">
        <li v-for="member in props.members" :key="member.id" class="flex flex-col gap-3 py-2">
          <div class="flex items-center justify-between gap-3">
            <span class="min-w-0 text-sm wrap-anywhere text-highlighted">{{ member.name }}</span>
            <UButton
              type="button"
              color="neutral"
              variant="outline"
              size="sm"
              icon="i-lucide-clock"
              :disabled="!hydrated"
              :aria-expanded="opened === member.id"
              :aria-label="t('inboxBoard.team.memberShift', { name: member.name })"
              :label="t('inboxBoard.team.shift')"
              :data-testid="`inbox-team-member-${member.id}`"
              @click="opened = opened === member.id ? null : member.id"
            />
          </div>
          <div v-if="opened === member.id" :data-testid="`inbox-team-member-hours-${member.id}`">
            <InboxWorkingHoursEditor v-if="shown" v-model="shown.hours" ranges-only :disabled="props.disabled" />
            <p v-else-if="cannotReply" class="text-sm text-muted">{{ t('inboxBoard.team.memberCannotReply') }}</p>
            <SharedPageState v-else :loading="!query.error.value" :error="query.error.value" @retry="query.refetch()" />
          </div>
        </li>
      </ul>
    </template>
  </div>
</template>
