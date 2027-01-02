<script setup lang="ts">
import type { InboxAssignmentPolicy, InboxTeam, InboxTeamWrite, InboxRef } from '@liwan/contracts'
import InboxBoardMemberHours from '@/components/inbox/board/InboxBoardMemberHours.vue'
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import InboxBoardTeamHours from '@/components/inbox/board/InboxBoardTeamHours.vue'
import InboxBoardTeamMembers from '@/components/inbox/board/InboxBoardTeamMembers.vue'
import { draftToHours, hoursToDraft, hoursValid } from '@/composables/inbox/inboxAutomation'
import { inboxModuleOpen, readsTeamMembers, teamIdOfStop, teamStop } from '@/composables/inbox/inboxBoardNodes'
import { agentShiftDrafts, useSaveInboxAgentShifts } from '@/composables/inbox/useInboxAgentShifts'
import { useInboxTeamWorkingHours, useSaveInboxTeamWorkingHours } from '@/composables/inbox/useInboxAutomation'
import { shiftRequestDrafts } from '@/composables/useInboxAgentHrShifts'
import { boardRequests, useInboxBoardDraft } from '@/composables/inbox/useInboxBoardDraft'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'
import { ASSIGNMENT_POLICIES, useDeleteInboxTeam, useInboxTeams, useInboxSettings, useSaveInboxTeam, useUpdateInboxSettings } from '@/composables/inbox/useInboxSettings'
import { saveErrorMessage } from '@/utils/formFeedback'
import { parsePositiveId } from '@/utils/routeParams'

/*
 * A team: its name, members and distribution, its own working hours, and the hours of its members. The reader sees one
 * draft and one Save; behind it are up to four kinds of request, each with its own right, so each part sends what it
 * changed. A part that is refused keeps its edit, and the ones before it stay saved.
 */
defineOptions({ inheritAttrs: false })
const props = defineProps<{ stop: string; readonly: boolean; supportReason?: string }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': []; 'saved': [stop: string, channelId: null] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const gate = useInboxBoardGate()
const readonly = () => props.readonly

/* The team itself. */
const NEW_TEAM: Pick<InboxTeam, 'name' | 'members' | 'assignment_policy'> = { name: '', members: [], assignment_policy: null }
const teamId = computed(() => teamIdOfStop(props.stop))
const teams = useInboxTeams()
const team = computed(() => (teamId.value === null ? NEW_TEAM : teams.data.value?.items.find(({ id }) => id === teamId.value)))
const info = useInboxBoardDraft(
  () => team.value,
  ({ name, members, assignment_policy }: typeof NEW_TEAM): InboxTeamWrite => ({ name, member_ids: members.map(({ id }) => id), assignment_policy }),
  readonly,
)
const named = computed(() => !!info.draft.value?.name.trim())
/** Who is in the team as edited: somebody just added has hours to set too. */
const picked = ref<InboxRef[]>([])
const members = computed(() => {
  const known = new Map([...team.value?.members ?? [], ...picked.value].map(person => [person.id, person]))
  return (info.draft.value?.member_ids ?? []).flatMap(id => known.get(id) ?? [])
})
const INHERIT = 'inherit'
const policyItems = computed(() => [
  { value: INHERIT, label: t('inboxBoard.team.policyInherit') },
  ...ASSIGNMENT_POLICIES.map(value => ({ value: value as string, label: t(`inboxBoard.distribution.assignment.${value}`) })),
])

/* Its own hours, which are an automation setting. */
const editsHours = computed(() => teamId.value !== null && gate.can('inbox.automation.manage') && inboxModuleOpen(gate.features, 'inbox.automation'))
const hoursQuery = useInboxTeamWorkingHours(() => (editsHours.value ? teamId.value : null))
const hours = useInboxBoardDraft(
  () => hoursQuery.data.value, ({ working_hours }: NonNullable<typeof hoursQuery.data.value>) => ({ own: working_hours && hoursToDraft(working_hours) }), readonly,
)

/* The members' hours: a company switch, and a weekly shift for each person. */
const readsSettings = computed(() => teamId.value !== null && gate.can('inbox.settings.manage'))
const settingsQuery = useInboxSettings(readsSettings)
const memberHours = useInboxBoardDraft(
  () => (readsSettings.value ? settingsQuery.data.value : undefined), ({ agent_shifts_enabled }: { agent_shifts_enabled: boolean }) => ({ agent_shifts_enabled }), readonly,
)
const { mutateAsync: saveShifts } = useSaveInboxAgentShifts()
const { shifts, ...shiftDrafts } = agentShiftDrafts(() => members.value, () => !props.readonly && memberHours.draft.value?.agent_shifts_enabled === true, saveShifts)
const { requests, ...requestDrafts } = shiftRequestDrafts()
const route = useRoute()
const namesMember = computed(() => members.value.some(({ id }) => id === parsePositiveId(route.query.member)))
/** Under the team's own hours; also where a switch that is on, a named member, or a user without the hours, would leave it out of reach. */
const showsMemberHours = computed(() => memberHours.draft.value !== null
  && (!editsHours.value || !!hours.draft.value?.own || memberHours.dirty.value || namesMember.value || settingsQuery.data.value?.agent_shifts_enabled === true))

/* Saving. */
const { mutateAsync: saveTeam } = useSaveInboxTeam()
const { mutateAsync: saveHours } = useSaveInboxTeamWorkingHours(() => teamId.value!)
const { mutateAsync: saveSettings } = useUpdateInboxSettings()
/** The draft became a team of its own, or its team was deleted: nothing is left to guard. */
const finished = ref(false)
/** What Save sends. */
const dirty = computed(() => !finished.value && (info.dirty.value || hours.dirty.value || memberHours.dirty.value || shiftDrafts.dirty.value))
/** What leaving would lose: a typed request too, which Save does not send. */
const unsaved = computed(() => dirty.value || (!finished.value && requestDrafts.dirty.value))
watch(unsaved, value => emit('update:dirty', value), { flush: 'sync' })
const valid = computed(() => named.value && (!hours.draft.value?.own || hoursValid(hours.draft.value.own)) && shiftDrafts.valid.value)
const { saving, failure, send } = boardRequests()
const nameError = computed(() => {
  const error = failure.value?.error as { field?: string; message: string } | undefined
  return error?.field === 'name' ? error.message : undefined
})
const { mutateAsync: remove, isPending: removing } = useDeleteInboxTeam(() => { finished.value = true })
const pending = computed(() => saving.value || removing.value)
const off = computed(() => !hydrated.value || pending.value || props.readonly)
const messageOf = (error: unknown) => saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
/** The fields of a write, with the name as the server stores it. */
const written = <T extends Partial<InboxTeamWrite>>(body: T): T => (body.name === undefined ? body : { ...body, name: body.name.trim() })

/** The requests this Save needs, in order; each one settles its own part of the draft. */
function requestsOf(id: number): (() => Promise<void>)[] {
  const requests: (() => Promise<void>)[] = []
  if (info.dirty.value) requests.push(async () => info.reset(await saveTeam({ id, body: written(info.changes()) })))
  if (hours.dirty.value) {
    const { own } = hours.draft.value!
    requests.push(async () => hours.reset(await saveHours(own && draftToHours(own))))
  }
  if (memberHours.dirty.value) requests.push(async () => memberHours.reset(await saveSettings(memberHours.changes())))
  return [...requests, ...shiftDrafts.requests()]
}
async function create() {
  const created = await saveTeam({ body: written(info.draft.value!) })
  finished.value = true
  emit('saved', teamStop(created.id), null)
}

async function submit() {
  if (off.value || !dirty.value || !valid.value) return
  if (await send(teamId.value === null ? [create] : requestsOf(teamId.value))) toast.add({ title: t('inbox.settings.saved'), color: 'success' })
}
function cancel() {
  info.reset()
  hours.reset()
  memberHours.reset()
  shiftDrafts.reset()
  requestDrafts.reset()
  emit('close')
}

const deleting = ref(false)
async function confirmDelete() {
  if (off.value || teamId.value === null) return
  try {
    await remove(teamId.value)
    emit('close')
  } catch (error) {
    toast.add({ title: messageOf(error), color: 'error' })
  }
}
</script>

<template>
  <InboxBoardPanelFrame
    :title="teamId === null ? t('inboxBoard.team.new') : team?.name ?? ''"
    :readonly="props.readonly"
    :dirty="dirty"
    :pending="pending"
    :can-save="valid"
    @save="submit"
    @cancel="cancel"
    @close="emit('close')"
  >
    <UAlert v-if="failure && !nameError" role="alert" color="error" variant="subtle" :title="t(failure.partly ? 'inboxBoard.partlySaved' : 'app.saveFailed')" :description="messageOf(failure.error)" data-testid="inbox-team-error" />
    <template v-if="info.draft.value">
      <UFormField :label="t('inbox.settings.name')" required :error="nameError">
        <UInput v-model="info.draft.value.name" class="w-full" maxlength="128" :disabled="off" data-testid="inbox-team-name" />
      </UFormField>
      <InboxBoardTeamMembers v-if="readsTeamMembers(gate)" v-model="info.draft.value.member_ids" :known="team?.members ?? []" :disabled="off" :support-reason="props.supportReason" @resolve="picked = $event" />
      <UFormField :label="t('inboxBoard.team.policy')" :description="t('inboxBoard.team.policyHint')">
        <USelect
          :model-value="info.draft.value.assignment_policy ?? INHERIT"
          :items="policyItems"
          class="w-full"
          :disabled="off"
          data-testid="inbox-team-policy"
          @update:model-value="info.draft.value.assignment_policy = $event === INHERIT ? null : $event as InboxAssignmentPolicy"
        />
      </UFormField>
    </template>
    <p v-if="teamId === null" class="text-sm text-muted">{{ t('inboxBoard.team.hoursAfterSave') }}</p>
    <SharedPageState v-if="editsHours" :loading="!hours.draft.value && !hoursQuery.error.value" :error="hours.draft.value ? undefined : hoursQuery.error.value" @retry="hoursQuery.refetch()">
      <InboxBoardTeamHours v-if="hours.draft.value" v-model="hours.draft.value.own" :disabled="off" />
    </SharedPageState>
    <SharedPageState v-if="readsSettings && settingsQuery.error.value && !memberHours.draft.value" :error="settingsQuery.error.value" @retry="settingsQuery.refetch()" />
    <InboxBoardMemberHours v-if="showsMemberHours && memberHours.draft.value" v-model:enabled="memberHours.draft.value.agent_shifts_enabled" v-model:shifts="shifts" v-model:requests="requests" :members="members" :empty="t('inboxBoard.team.noMembers')" :disabled="off" />
    <SharedInlineConfirm
      v-if="deleting && team"
      :title="t('inboxBoard.team.deleteTitle', { name: team.name })"
      :description="t('inboxBoard.team.deleteDescription')"
      :confirm-label="t('inbox.settings.delete')"
      :pending="removing"
      @confirm="confirmDelete"
      @cancel="deleting = false"
    />
    <template v-if="teamId !== null" #footer-start>
      <UButton type="button" color="error" variant="ghost" size="sm" square icon="i-lucide-trash-2" :disabled="off" :aria-label="t('inbox.settings.remove', { name: team?.name ?? '' })" data-testid="inbox-board-team-delete" @click="deleting = true" />
    </template>
  </InboxBoardPanelFrame>
</template>
