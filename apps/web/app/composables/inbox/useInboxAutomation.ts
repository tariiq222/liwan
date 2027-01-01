import type { MaybeRefOrGetter } from 'vue'
import { fetchAllPages } from '../../utils/pagedList'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  InboxAutomationChannelListSchema,
  InboxChannelAutomationSchema,
  InboxTeamWorkingHoursSchema,
  InboxRuleListSchema,
  InboxRuleSchema,
  InboxRuleTestResultSchema,
  InboxWorkingHoursSchema,
  type InboxChannelAutomationWrite,
  type InboxRule,
  type InboxRuleTest,
  type InboxRuleWrite,
  type InboxWorkingHours,
} from '@liwan/contracts'
import { insertAfter } from './inboxBoardOrder'
import { inboxSettingsKeys } from './useInboxSettings'

// Same 'inbox' root as the staff keys, so the bus invalidation of ['inbox'] refreshes the automation screens too.

export const inboxAutomationKeys = {
  channels: ['inbox', 'automation-channels'] as const,
  hours: ['inbox', 'working-hours'] as const,
  teamHours: (id: number) => ['inbox', 'working-hours', 'team', id] as const,
  automation: (channelId: number) => ['inbox', 'automation', channelId] as const,
  rules: ['inbox', 'rules'] as const,
}

/** The channels an automation manager may pick (id, name and provider capabilities): the channel list itself needs the channel-admin capability. */
export function useInboxAutomationChannels(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: inboxAutomationKeys.channels,
    enabled,
    retry: false,
    queryFn: () => fetchAllPages(offset => $api('/api/v1/inbox/automation/channels', { query: { limit: 200, offset }, schema: InboxAutomationChannelListSchema })),
  })
}

export function useInboxWorkingHours() {
  const { $api } = useApi()
  return useQuery({
    queryKey: inboxAutomationKeys.hours,
    retry: false,
    queryFn: () => $api('/api/v1/inbox/working-hours', { schema: InboxWorkingHoursSchema }),
  })
}

export function useSaveInboxWorkingHours() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: InboxWorkingHours) => $api('/api/v1/inbox/working-hours', { method: 'PUT', body, schema: InboxWorkingHoursSchema }),
    onSuccess: hours => qc.setQueryData(inboxAutomationKeys.hours, hours),
  })
}

/** A team's own hours; `working_hours` is null while it follows the company's. */
export function useInboxTeamWorkingHours(teamId: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inboxAutomationKeys.teamHours(toValue(teamId) ?? 0)),
    enabled: computed(() => !!toValue(teamId)),
    retry: false,
    queryFn: () => $api(`/api/v1/inbox/teams/${toValue(teamId)}/working-hours`, { schema: InboxTeamWorkingHoursSchema }),
  })
}

export function useSaveInboxTeamWorkingHours(teamId: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (workingHours: InboxWorkingHours | null) => $api(`/api/v1/inbox/teams/${toValue(teamId)}/working-hours`, {
      method: 'PUT', body: { working_hours: workingHours }, schema: InboxTeamWorkingHoursSchema,
    }),
    onSuccess: value => qc.setQueryData(inboxAutomationKeys.teamHours(toValue(teamId)), value),
  })
}

export function useInboxChannelAutomation(channelId: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inboxAutomationKeys.automation(toValue(channelId) ?? 0)),
    enabled: computed(() => !!toValue(channelId)),
    retry: false,
    queryFn: () => $api(`/api/v1/inbox/channels/${toValue(channelId)}/automation`, { schema: InboxChannelAutomationSchema }),
  })
}

export function useSaveInboxChannelAutomation(channelId: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: Partial<InboxChannelAutomationWrite>) => $api(`/api/v1/inbox/channels/${toValue(channelId)}/automation`, { method: 'PATCH', body, schema: InboxChannelAutomationSchema }),
    onSuccess: (automation) => {
      qc.setQueryData(inboxAutomationKeys.automation(toValue(channelId)), automation)
      // The channel says what TikTok refused to switch on (`tiktok_pauses`).
      void qc.invalidateQueries({ queryKey: inboxSettingsKeys.channel(toValue(channelId)) })
    },
  })
}

const RULES = '/api/v1/inbox/rules'
/** Every rule needs to be loaded for the reorder (it sends all ids), so the list asks for the route's whole cap. */
export const INBOX_RULES_LIMIT = 500

export function useInboxRules(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: inboxAutomationKeys.rules,
    enabled,
    retry: false,
    queryFn: () => $api(RULES, { query: { limit: INBOX_RULES_LIMIT }, schema: InboxRuleListSchema }),
  })
}

interface RuleList { items: InboxRule[]; total: number }

/** Edits a rule. `accepted` runs before the list changes on the screen, so that a form stops guarding its draft first. */
export function useSaveInboxRule(accepted: () => void) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id: number; body: Partial<InboxRuleWrite> }) => $api(`${RULES}/${id}`, { method: 'PATCH', body, schema: InboxRuleSchema }),
    onSuccess: (saved) => {
      accepted()
      qc.setQueryData<RuleList>(inboxAutomationKeys.rules, list => list && { ...list, items: list.items.map(rule => (rule.id === saved.id ? saved : rule)) })
    },
    // A refusal may mean that somebody else deleted the rule.
    onSettled: () => { void qc.invalidateQueries({ queryKey: inboxAutomationKeys.rules }) },
  })
}

/**
 * Adds a rule right after the rule `after`, first when it is null. The server puts a new rule last, so a second request
 * moves it. When only that one is refused the rule is saved, stays last, and `refusal` says why.
 */
export function useAddInboxRule() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ body, after }: { body: InboxRuleWrite; after: number | null }) => {
      const rule = await $api(RULES, { method: 'POST', body, schema: InboxRuleSchema })
      const others = (qc.getQueryData<RuleList>(inboxAutomationKeys.rules)?.items ?? []).filter(({ id }) => id !== rule.id)
      try {
        const ids = insertAfter(others.map(({ id }) => id), rule.id, after)
        const list: RuleList = await $api(`${RULES}/reorder`, { method: 'POST', body: { ids }, schema: InboxRuleListSchema })
        return { rule, list, refusal: null }
      }
      catch (refusal) {
        return { rule, list: { items: [...others, rule], total: others.length + 1 }, refusal }
      }
    },
    onSuccess: ({ list }) => { qc.setQueryData(inboxAutomationKeys.rules, list) },
    onSettled: () => { void qc.invalidateQueries({ queryKey: inboxAutomationKeys.rules }) },
  })
}

/** Deletes a rule; `accepted` as in `useSaveInboxRule`. */
export function useDeleteInboxRule(accepted: () => void) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(`${RULES}/${id}`, { method: 'DELETE' }),
    onSuccess: accepted,
    onSettled: () => qc.invalidateQueries({ queryKey: inboxAutomationKeys.rules }),
  })
}

export function useReorderInboxRules() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (ids: number[]) => $api(`${RULES}/reorder`, { method: 'POST', body: { ids }, schema: InboxRuleListSchema }),
    onSuccess: list => qc.setQueryData(inboxAutomationKeys.rules, list),
    onSettled: () => qc.invalidateQueries({ queryKey: inboxAutomationKeys.rules }),
  })
}

/** The dry run behind the "try it" box: nothing is sent or changed. */
export function useTestInboxRules() {
  const { $api } = useApi()
  return useMutation({
    mutationFn: (body: InboxRuleTest) => $api(`${RULES}/test`, { method: 'POST', body, schema: InboxRuleTestResultSchema }),
  })
}
