<script setup lang="ts">
import type { InboxAssignmentPolicy, InboxSettings, InboxUnavailableRelease } from '@liwan/contracts'
import InboxBoardMemberHours from '@/components/inbox/board/InboxBoardMemberHours.vue'
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import { useInboxAgents } from '@/composables/inbox/useInbox'
import { agentShiftDrafts, useSaveInboxAgentShifts } from '@/composables/inbox/useInboxAgentShifts'
import { shiftRequestDrafts } from '@/composables/useInboxAgentHrShifts'
import { boardRequests, useInboxBoardDraft } from '@/composables/inbox/useInboxBoardDraft'
import { useInboxSharedBox } from '@/composables/inbox/inboxFeatures'
import { ASSIGNMENT_POLICIES, useInboxTeams, useInboxSettings, useUpdateInboxSettings } from '@/composables/inbox/useInboxSettings'
import { saveErrorMessage } from '@/utils/formFeedback'
import { parsePositiveId } from '@/utils/routeParams'

// Who gets a conversation the rules left without an assignee, what happens to those of an agent who becomes unavailable,
// and the hours of the agents who are in no team, for distribution picks among them too. All of it belongs to the team
// module, except the choice of who gets a conversation: in the shared box (`useInboxSharedBox`) it picks among all staff
// and is the only thing shown.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ readonly: boolean }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const query = useInboxSettings()
const { mutateAsync: save } = useUpdateInboxSettings()
const policies = useInboxBoardDraft(
  () => query.data.value,
  ({ assignment_policy, unavailable_release, agent_shifts_enabled }: InboxSettings) => ({ assignment_policy, unavailable_release, agent_shifts_enabled }),
  () => props.readonly,
)
const { draft } = policies
const shared = useInboxSharedBox()

/* The hours of the agents who are in no team; a member's are among the settings of the team. */
const shiftsOn = computed(() => !shared.value && draft.value?.agent_shifts_enabled === true)
const route = useRoute()
/** They are listed while shifts are on, and also when the address names a person; never in the shared box. */
const listsPeople = computed(() => shiftsOn.value || (!shared.value && parsePositiveId(route.query.member) !== null))
const agents = useInboxAgents(listsPeople)
const teams = useInboxTeams(listsPeople)
const teamless = computed(() => {
  if (!agents.data.value || !teams.data.value) return undefined
  const members = new Set(teams.data.value.items.flatMap(team => team.members.map(({ id }) => id)))
  return agents.data.value.items.filter(({ id }) => !members.has(id)).map(({ id, name }) => ({ id, name }))
})
const { mutateAsync: saveShifts } = useSaveInboxAgentShifts()
const { shifts, ...shiftDrafts } = agentShiftDrafts(() => teamless.value ?? [], () => !props.readonly && shiftsOn.value, saveShifts)

const { saving, failure, send } = boardRequests()
const { requests, ...requestDrafts } = shiftRequestDrafts()
/** What Save sends. */
const dirty = computed(() => policies.dirty.value || shiftDrafts.dirty.value)
/** What leaving would lose: a typed request too, which Save does not send. */
const unsaved = computed(() => dirty.value || requestDrafts.dirty.value)
watch(unsaved, value => emit('update:dirty', value), { flush: 'sync' })
const off = computed(() => !hydrated.value || saving.value || props.readonly)
const RELEASES: readonly InboxUnavailableRelease[] = ['keep', 'release']
const assignments = computed(() => ASSIGNMENT_POLICIES.map(value => ({ value, label: t(`inboxBoard.distribution.assignment.${value}`), description: t(`inboxBoard.distribution.assignmentHint.${value}`) })))
const releases = computed(() => RELEASES.map(value => ({ value, label: t(`inboxBoard.distribution.release.${value}`), description: t(`inboxBoard.distribution.releaseHint.${value}`) })))

async function submit() {
  if (off.value || !dirty.value || !shiftDrafts.valid.value) return
  const requests = [
    ...(policies.dirty.value ? [async () => policies.reset(await save(policies.changes()))] : []),
    ...shiftDrafts.requests(),
  ]
  if (await send(requests)) toast.add({ title: t('inbox.settings.saved'), color: 'success' })
}
function cancel() {
  policies.reset()
  shiftDrafts.reset()
  requestDrafts.reset()
  emit('close')
}
</script>

<template>
  <InboxBoardPanelFrame
    :title="t('inboxBoard.units.distribution.title')"
    :readonly="props.readonly"
    :dirty="dirty"
    :pending="saving"
    :can-save="shiftDrafts.valid.value"
    @save="submit"
    @cancel="cancel"
    @close="emit('close')"
  >
    <SharedPageState :loading="!draft && !query.error.value" :error="draft ? undefined : query.error.value" @retry="query.refetch()">
      <div v-if="draft" class="flex flex-col gap-4">
        <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="t(failure.partly ? 'inboxBoard.partlySaved' : 'app.saveFailed')" :description="saveErrorMessage(failure.error, t('errors.generic'), t('errors.saveUncertain'))" data-testid="inbox-distribution-error" />
        <UFormField :label="t('inboxBoard.distribution.assignmentLabel')" :description="shared ? undefined : t('inboxBoard.distribution.assignmentDescription')">
          <SharedOptionCards :model-value="draft.assignment_policy" :options="assignments" :label="t('inboxBoard.distribution.assignmentLabel')" :disabled="off" data-testid="inbox-assignment" @update:model-value="draft.assignment_policy = $event as InboxAssignmentPolicy" />
        </UFormField>
        <template v-if="!shared">
          <UFormField :label="t('inboxBoard.distribution.releaseLabel')" :description="t('inboxBoard.distribution.releaseDescription')">
            <SharedOptionCards :model-value="draft.unavailable_release" :options="releases" :label="t('inboxBoard.distribution.releaseLabel')" :disabled="off" data-testid="inbox-unavailable-release" @update:model-value="draft.unavailable_release = $event as InboxUnavailableRelease" />
          </UFormField>
          <InboxBoardMemberHours
            v-model:enabled="draft.agent_shifts_enabled"
            v-model:shifts="shifts"
            v-model:requests="requests"
            :members="teamless"
            :title="t('inboxBoard.distribution.teamless')"
            :hint="t('inboxBoard.distribution.teamlessHint')"
            :empty="t('inboxBoard.distribution.noTeamless')"
            :error="agents.error.value ?? teams.error.value"
            :disabled="off"
            @retry="agents.refetch(), teams.refetch()"
          />
        </template>
      </div>
    </SharedPageState>
  </InboxBoardPanelFrame>
</template>
