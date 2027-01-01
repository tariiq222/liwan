<script setup lang="ts">
import type { InboxRef } from '@liwan/contracts'
import InboxAgentHrShifts from '@/components/inbox/InboxAgentHrShifts.vue'
import InboxWorkingHoursEditor from '@/components/inbox/InboxWorkingHoursEditor.vue'
import { agentShiftDraft, agentShiftEdited, useInboxAgentShifts, type AgentShiftDraft } from '@/composables/inbox/useInboxAgentShifts'
import { useHrOwnsAgentShifts, useInboxAgentShiftSource, useInboxShiftOwnership } from '@/composables/useInboxAgentHrShifts'
import { parsePositiveId } from '@/utils/routeParams'

// The hours of each person listed: one switch for the whole company, then the weekly shift of the one that is opened. A
// shift belongs to the person and not to a team; it only decides when automatic distribution may pick them. While HR
// owns a person's working time, HR's week stands in the place of the shift, which is neither read nor saved.
const enabled = defineModel<boolean>('enabled', { required: true })
/** The shifts opened so far, by user, so that an edit survives opening another member. */
const shifts = defineModel<Record<number, AgentShiftDraft>>('shifts', { required: true })
const props = defineProps<{
  /** Undefined until they are known. */
  members: InboxRef[] | undefined
  /** Who is listed, when it is not the members of the open team. */
  title?: string
  hint?: string
  /** Said when nobody is listed. */
  empty: string
  error?: unknown
  disabled: boolean
}>()
const emit = defineEmits<{ retry: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()

const opened = ref<number | null>(null)
/** The person the address names, once they are listed; opened once, so closing them holds. */
const route = useRoute()
const named = computed(() => {
  const id = parsePositiveId(route.query.member)
  return enabled.value && props.members?.some(member => member.id === id) ? id : null
})
watch(named, (userId) => { if (userId !== null) opened.value = userId }, { immediate: true })

const hrOwns = useHrOwnsAgentShifts()
const ownership = useInboxShiftOwnership(hrOwns)
const source = useInboxAgentShiftSource(opened, hrOwns)
const managed = computed(() => (hrOwns.value && source.data.value?.managed_by === 'hr' ? source.data.value : null))
/** The person whose inbox shift is read: the opened one, once it is known that HR does not own it. */
const shiftOwner = computed(() => (!hrOwns.value || source.data.value?.managed_by === 'inbox' ? opened.value : null))
const query = useInboxAgentShifts(shiftOwner)
const shown = computed(() => (shiftOwner.value === null ? undefined : shifts.value[shiftOwner.value]))
watch([shiftOwner, query.data], ([userId, stored]) => {
  if (userId === null || !stored || (shown.value && agentShiftEdited(shown.value))) return
  shifts.value = { ...shifts.value, [userId]: agentShiftDraft(stored) }
}, { immediate: true })
/** A shift HR turns out to own leaves the draft, so the panel's Save stops sending it. */
watch(managed, (owned) => {
  if (!owned || opened.value === null || !shifts.value[opened.value]) return
  const { [opened.value]: _dropped, ...rest } = shifts.value
  shifts.value = rest
}, { immediate: true })
const failed = computed(() => (shiftOwner.value === null ? source : query))
/** Only a member who may reply gets conversations; the server knows no shift of another. */
const cannotReply = computed(() => (failed.value.error.value as { status?: number } | null)?.status === 404)
</script>

<template>
  <div class="flex flex-col gap-3">
    <SharedSettingRow :label="t('inboxBoard.team.memberHours')" :description="t('inboxBoard.team.memberHoursHint')">
      <USwitch v-model="enabled" :aria-label="t('inboxBoard.team.memberHours')" :disabled="props.disabled" data-testid="inbox-team-member-hours" />
    </SharedSettingRow>
    <div v-if="hrOwns && ownership.data.value" class="text-xs text-muted" data-testid="inbox-team-member-hours-followers">
      <p>{{ t('inboxBoard.team.hrHours.followers', { count: ownership.data.value.managed_by_hr, total: ownership.data.value.agents }) }}</p>
      <p>{{ t('inboxBoard.team.hrHours.followersHint') }}</p>
    </div>
    <template v-if="enabled">
      <div v-if="props.title">
        <p class="text-sm font-medium text-highlighted">{{ props.title }}</p>
        <p class="text-xs text-muted">{{ props.hint }}</p>
      </div>
      <SharedPageState v-if="!props.members" :loading="!props.error" :error="props.error" @retry="emit('retry')" />
      <p v-else-if="!props.members.length" class="text-sm text-muted">{{ props.empty }}</p>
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
            <InboxAgentHrShifts v-if="managed" :user-id="member.id" :source="managed" :disabled="props.disabled" />
            <InboxWorkingHoursEditor v-else-if="shown" v-model="shown.hours" ranges-only :disabled="props.disabled" />
            <p v-else-if="cannotReply" class="text-sm text-muted">{{ t('inboxBoard.team.memberCannotReply') }}</p>
            <SharedPageState v-else :loading="!failed.error.value" :error="failed.error.value" @retry="failed.refetch()" />
          </div>
        </li>
      </ul>
    </template>
  </div>
</template>
