import { computed, ref, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { InboxAgentShiftSourceSchema, InboxShiftOwnershipSchema, InboxShiftRequestSchema, type InboxAgentShiftSource, type InboxShiftRequest, type InboxShiftRequestCreate } from '@liwan/contracts'
import { inboxKeys } from './inbox/useInbox'
import { useInboxFeature } from './inbox/inboxFeatures'

// An agent whose working time HR owns (the inbox bridge to HR): the inbox shows HR's week and asks HR for a change.

/** A request as it is being typed, before it is sent. */
export interface ShiftRequestDraft { from: string | null; to: string | null; note: string }
export const emptyShiftRequest = (): ShiftRequestDraft => ({ from: null, to: null, note: '' })
export const shiftRequestTyped = ({ from, to, note }: ShiftRequestDraft) => !!(from || to || note.trim())

/** The requests typed on a panel, by person: its Save sends none of them, and leaving it would lose each one. */
export function shiftRequestDrafts() {
  const requests = ref<Record<number, ShiftRequestDraft>>({})
  return {
    requests,
    dirty: computed(() => Object.values(requests.value).some(shiftRequestTyped)),
    reset: () => { requests.value = {} },
  }
}

export const shiftSourceKey = (userId: number) => [...inboxKeys.agents, 'shift-source', userId] as const

/** Whether every one of these features is held, at read level or to write. */
function useAllFeatures(keys: readonly string[], write = false) {
  const held = keys.map(key => useInboxFeature(key, write))
  return computed(() => held.every(feature => feature.value))
}
const OWNERSHIP_FEATURES = ['hr.enabled', 'hr.shifts', 'inbox.team'] as const

export const useHrOwnsAgentShifts = () => useAllFeatures(OWNERSHIP_FEATURES)
/** Whether a change may be asked of HR, or a pending one withdrawn. */
export const useHrAgentShiftsWritable = () => useAllFeatures(['inbox.enabled', ...OWNERSHIP_FEATURES], true)

export function useInboxAgentShiftSource(userId: MaybeRefOrGetter<number | null>, enabled: MaybeRefOrGetter<boolean>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => shiftSourceKey(toValue(userId) ?? 0)),
    enabled: computed(() => !!toValue(userId) && toValue(enabled)),
    retry: false,
    queryFn: ({ signal }) => $api(`/api/v1/inbox/agents/${toValue(userId)}/shift-source`, { signal, schema: InboxAgentShiftSourceSchema }),
  })
}

/** A write on the agent's request: the answer is their latest request; a refusal reads the source again. */
function useShiftRequestMutation<Variables>(userId: MaybeRefOrGetter<number>, send: (base: string, variables: Variables) => Promise<InboxShiftRequest>, onDone?: () => void) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (variables: Variables) => send(`/api/v1/inbox/agents/${toValue(userId)}/shift-requests`, variables),
    onSuccess: (request) => {
      qc.setQueryData<InboxAgentShiftSource>(shiftSourceKey(toValue(userId)), source => source && { ...source, request })
      onDone?.()
    },
    onError: () => qc.invalidateQueries({ queryKey: shiftSourceKey(toValue(userId)) }),
  })
}

/** `onSent` runs once the request is stored, also after the card that sent it is gone. */
export function useRaiseInboxShiftRequest(userId: MaybeRefOrGetter<number>, onSent: () => void) {
  const { $api } = useApi()
  return useShiftRequestMutation(userId, (base, body: InboxShiftRequestCreate) => $api(base, { method: 'POST', body, schema: InboxShiftRequestSchema }), onSent)
}

export function useWithdrawInboxShiftRequest(userId: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  return useShiftRequestMutation(userId, (base, requestId: number) => $api(`${base}/${requestId}/withdraw`, { method: 'POST', schema: InboxShiftRequestSchema }))
}

export function useInboxShiftOwnership(enabled: MaybeRefOrGetter<boolean>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: [...inboxKeys.agents, 'shift-ownership'],
    enabled: computed(() => toValue(enabled)),
    retry: false,
    queryFn: ({ signal }) => $api('/api/v1/inbox/hr/shift-ownership', { signal, schema: InboxShiftOwnershipSchema }),
  })
}
