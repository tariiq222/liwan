import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, ref, type MaybeRefOrGetter } from 'vue'
import { InboxAgentShiftsSchema, type InboxAgentShifts, type InboxRef } from '@liwan/contracts'
import { draftToHours, emptyHoursDraft, hoursToDraft, hoursValid, type HoursDraft } from './inboxAutomation'
import { shiftSourceKey } from '../useInboxAgentHrShifts'
import { inboxKeys } from './useInbox'

const shiftsKey = (userId: number) => [...inboxKeys.agents, 'shifts', userId] as const

/** An agent's weekly shift ranges (inbox.settings.manage); no ranges means the agent is always in shift. */
export function useInboxAgentShifts(userId: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => shiftsKey(toValue(userId) ?? 0)),
    enabled: computed(() => !!toValue(userId)),
    retry: false,
    queryFn: ({ signal }) => $api(`/api/v1/inbox/agents/${toValue(userId)}/shifts`, { signal, schema: InboxAgentShiftsSchema }),
  })
}

export function useSaveInboxAgentShifts() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ userId, body }: { userId: number; body: InboxAgentShifts }) => $api(`/api/v1/inbox/agents/${userId}/shifts`, { method: 'PUT', body, schema: InboxAgentShiftsSchema }),
    onSuccess: async (shifts, { userId }) => {
      // A new shift changes who is in shift now, so the agent list is read again.
      await qc.invalidateQueries({ queryKey: inboxKeys.agents })
      qc.setQueryData(shiftsKey(userId), shifts)
    },
    // HR took the hours over since they were opened: who owns them is read again.
    onError: async (error, { userId }) => {
      if ((error as { code?: string }).code === 'shifts_managed_by_hr') await qc.invalidateQueries({ queryKey: shiftSourceKey(userId) })
    },
  })
}

/** An agent's weekly shift while it is edited, beside the stored one it started from. */
export interface AgentShiftDraft { hours: HoursDraft; stored: string }

export function agentShiftDraft(shifts: InboxAgentShifts): AgentShiftDraft {
  // A shift has no timezone and no holidays of its own.
  const hours = hoursToDraft({ timezone: emptyHoursDraft().timezone, days: shifts.ranges, holidays: [] })
  return { hours, stored: JSON.stringify(hours) }
}
export const agentShiftEdited = ({ hours, stored }: AgentShiftDraft) => JSON.stringify(hours) !== stored

/**
 * The shifts a panel edits, by person. Only those of the people it lists, while shifts are on, are part of its draft; an
 * edit of somebody who left the list waits for them to come back.
 */
export function agentShiftDrafts(
  people: () => readonly InboxRef[], on: () => boolean, save: (shift: { userId: number; body: InboxAgentShifts }) => Promise<InboxAgentShifts>,
) {
  const shifts = ref<Record<number, AgentShiftDraft>>({})
  const edited = computed(() => (on() ? people() : []).flatMap(({ id }) => {
    const shift = shifts.value[id]
    return shift && agentShiftEdited(shift) ? [{ userId: id, hours: shift.hours }] : []
  }))
  return {
    shifts,
    dirty: computed(() => edited.value.length > 0),
    valid: computed(() => edited.value.every(({ hours }) => hoursValid(hours))),
    requests: () => edited.value.map(({ userId, hours }) => async () => {
      const stored = await save({ userId, body: { ranges: draftToHours(hours).days } })
      shifts.value = { ...shifts.value, [userId]: agentShiftDraft(stored) }
    }),
    reset: () => { shifts.value = {} },
  }
}
