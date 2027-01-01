<script setup lang="ts">
import type { InboxRef } from '@liwan/contracts'
import InboxAgentHrShifts from '@/components/inbox/InboxAgentHrShifts.vue'
import InboxWorkingHoursEditor from '@/components/inbox/InboxWorkingHoursEditor.vue'
import { agentShiftDraft, agentShiftEdited, useInboxAgentShifts, type AgentShiftDraft } from '@/composables/inbox/useInboxAgentShifts'
import { emptyShiftRequest, useHrOwnsAgentShifts, useInboxAgentShiftSource, useInboxShiftOwnership, type ShiftRequestDraft } from '@/composables/useInboxAgentHrShifts'
import { parsePositiveId } from '@/utils/routeParams'

// The hours of each person listed: one switch for the whole company, then the weekly shift of the one that is opened. A
// shift belongs to the person and not to a team; it only decides when automatic distribution may pick them. While HR
// owns a person's working time, HR's week stands in the place of the shift, which is neither read nor saved. The person
// the address names is listed with their request even while the switch is off.
const enabled = defineModel<boolean>('enabled', { required: true })
/** The shifts opened so far, by user, so that an edit survives opening another member. */
const shifts = defineModel<Record<number, AgentShiftDraft>>('shifts', { required: true })
/** What is typed of a request to HR, by user. */
const requests = defineModel<Record<number, ShiftRequestDraft>>('requests', { required: true })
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
function forgetRequest(userId: number) {
  const { [userId]: _sent, ...rest } = requests.value
  requests.value = rest
}

/** The person the address names, once they are listed; opened once, so closing them holds. */
const route = useRoute()
const namedId = computed(() => parsePositiveId(route.query.member))
const named = computed(() => (props.members?.some(member => member.id === namedId.value) ? namedId.value : null))
watch(named, (userId) => { if (userId !== null) opened.value = userId }, { immediate: true })

const hrOwns = useHrOwnsAgentShifts()
const ownership = useInboxShiftOwnership(hrOwns)
/** With the switch off only the named person is listed, for what HR has of them; until the people are known, so is the wait for them. */
const listsPeople = computed(() => enabled.value || (hrOwns.value && namedId.value !== null && (!props.members || named.value !== null)))
const listed = computed(() => (enabled.value ? props.members : props.members?.filter(member => member.id === named.value)))
const source = useInboxAgentShiftSource(opened, hrOwns)
const managed = computed(() => (hrOwns.value && source.data.value?.managed_by === 'hr' ? source.data.value : null))
/** HR's side of the opened person: their week while HR owns them, and the caller's request whoever owns them now. */
const fromHr = computed(() => {
  const data = hrOwns.value ? source.data.value : undefined
  return data && (data.managed_by === 'hr' || data.request) ? data : null
})
/** The person whose inbox shift is read: the opened one, with shifts on, once it is known that HR does not own it. */
const shiftOwner = computed(() => (enabled.value && (!hrOwns.value || source.data.value?.managed_by === 'inbox') ? opened.value : null))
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
    <template v-if="listsPeople">
      <div v-if="props.title">
        <p class="text-sm font-medium text-highlighted">{{ props.title }}</p>
        <p class="text-xs text-muted">{{ props.hint }}</p>
      </div>
      <SharedPageState v-if="!listed" :loading="!props.error" :error="props.error" @retry="emit('retry')" />
      <p v-else-if="!listed.length" class="text-sm text-muted">{{ props.empty }}</p>
      <ul v-else class="flex flex-col divide-y divide-default">
        <li v-for="member in listed" :key="member.id" class="flex flex-col gap-3 py-2">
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
            <InboxAgentHrShifts
              v-if="fromHr"
              :user-id="member.id"
              :source="fromHr"
              :draft="requests[member.id] ?? emptyShiftRequest()"
              :disabled="props.disabled"
              :sent="() => forgetRequest(member.id)"
              @update:draft="requests = { ...requests, [member.id]: $event }"
            />
            <template v-if="!managed">
              <InboxWorkingHoursEditor v-if="shown" v-model="shown.hours" ranges-only :disabled="props.disabled" />
              <p v-else-if="cannotReply" class="text-sm text-muted">{{ t('inboxBoard.team.memberCannotReply') }}</p>
              <!-- With the switch off there is no shift to wait for once HR has answered. -->
              <SharedPageState v-else-if="enabled || !source.data.value" :loading="!failed.error.value" :error="failed.error.value" @retry="failed.refetch()" />
            </template>
          </div>
        </li>
      </ul>
    </template>
  </div>
</template>
