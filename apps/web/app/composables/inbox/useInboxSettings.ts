import type { MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/vue-query'
import {
  InboxCannedReplyListSchema,
  InboxCannedReplySchema,
  InboxChannelAccountListSchema,
  InboxChannelListSchema,
  InboxChannelSchema,
  InboxChannelWorkListSchema,
  InboxChannelProviderRefSchema,
  InboxEventListSchema,
  InboxEventSchema,
  InboxDepartmentListSchema,
  InboxDepartmentSchema,
  InboxAttachmentSchema,
  InboxPresetPreviewSchema,
  InboxSettingsSchema,
  InboxTagListSchema,
  InboxTagSchema,
  InboxTemplateListSchema,
  InboxTemplateSchema,
  type InboxAssignmentPolicy,
  type InboxCannedReplyWrite,
  type InboxChannelCreate,
  type InboxChannelKind,
  type InboxEventState,
  type InboxChannelPatch,
  type InboxDepartmentWrite,
  type InboxPresetKey,
  type InboxSettingsPatch,
  type InboxTagWrite,
  type InboxTemplateWrite,
} from '@liwan/contracts'
import { fileToBase64 } from '../../utils/attachmentFile'
import { fetchAllPages } from '../../utils/pagedList'
import { inboxKeys } from './useInbox'
import { inboxAutomationKeys } from './useInboxAutomation'
import { useInboxTeamEnabled } from './inboxFeatures'

// Same 'inbox' root as the staff keys, so the bus invalidation of ['inbox'] refreshes the settings too.
export const inboxSettingsKeys = {
  settings: ['inbox', 'settings'] as const,
  departments: ['inbox', 'departments'] as const,
  channels: ['inbox', 'channels'] as const,
  workChannels: ['inbox', 'channels', 'work'] as const,
  channel: (id: number) => ['inbox', 'channel', id] as const,
  channelAccounts: (kind: InboxChannelKind) => ['inbox', 'channel-accounts', kind] as const,
  channelRef: (id: number) => ['inbox', 'channel-ref', id] as const,
  channelEvents: (id: number) => ['inbox', 'channel-events', id] as const,
  presetPreview: (key: InboxPresetKey) => ['inbox', 'preset-preview', key] as const,
}

/** Who a conversation without an assignee goes to; the first one leaves it to the agents. */
export const ASSIGNMENT_POLICIES: readonly InboxAssignmentPolicy[] = ['manual', 'round_robin', 'least_open']

export function useInboxSettings(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: inboxSettingsKeys.settings,
    enabled: () => toValue(enabled),
    queryFn: () => $api('/api/v1/settings/inbox', { schema: InboxSettingsSchema }),
  })
}

export function useUpdateInboxSettings() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: InboxSettingsPatch) => $api('/api/v1/settings/inbox', { method: 'PATCH', body, schema: InboxSettingsSchema }),
    onSuccess: settings => qc.setQueryData(inboxSettingsKeys.settings, settings),
  })
}

/** What applying a sector preset would add or set, read when its details are opened. */
export function useInboxPresetPreview(key: MaybeRefOrGetter<InboxPresetKey | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inboxSettingsKeys.presetPreview(toValue(key) ?? 'clinic')),
    enabled: computed(() => toValue(key) !== null),
    retry: false,
    queryFn: () => $api(`/api/v1/settings/inbox/presets/${toValue(key)}`, { schema: InboxPresetPreviewSchema }),
  })
}

/** A sector preset adds its missing departments, tags and canned replies and sets the policy; every list is reloaded. */
export function useApplyInboxPreset() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (key: InboxPresetKey) => $api(`/api/v1/settings/inbox/presets/${key}`, { method: 'POST', schema: InboxSettingsSchema }),
    onSuccess: () => qc.invalidateQueries({ queryKey: inboxKeys.all }),
  })
}

/** The departments belong to the team module: while it is off the server refuses the list, so it is not asked for. */
export function useInboxDepartments(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const teamOn = useInboxTeamEnabled()
  return useQuery({
    queryKey: inboxSettingsKeys.departments,
    enabled: computed(() => teamOn.value && toValue(enabled)),
    retry: false,
    // Every page: a picker needs them all, and so does telling who is in no team.
    queryFn: () => fetchAllPages(offset => $api('/api/v1/inbox/departments', { query: { limit: 200, offset }, schema: InboxDepartmentListSchema })),
  })
}

/** The channels and the rules carry the name of their department, and lose a deleted one. */
const refreshDepartments = (qc: QueryClient) => Promise.all(
  [inboxSettingsKeys.departments, inboxSettingsKeys.channels, inboxAutomationKeys.rules].map(queryKey => qc.invalidateQueries({ queryKey })),
)

export function useSaveInboxDepartment() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id?: number; body: InboxDepartmentWrite | Partial<InboxDepartmentWrite> }) => id
      ? $api(`/api/v1/inbox/departments/${id}`, { method: 'PATCH', body, schema: InboxDepartmentSchema })
      : $api('/api/v1/inbox/departments', { method: 'POST', body, schema: InboxDepartmentSchema }),
    onSuccess: () => refreshDepartments(qc),
  })
}

/** `accepted` runs before the lists change on the screen, so that a form stops guarding its draft first. */
export function useDeleteInboxDepartment(accepted: () => void) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(`/api/v1/inbox/departments/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      accepted()
      return refreshDepartments(qc)
    },
  })
}

export function useSaveInboxTag() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id?: number; body: InboxTagWrite }) => id
      ? $api(`/api/v1/inbox/tags/${id}`, { method: 'PATCH', body, schema: InboxTagSchema })
      : $api('/api/v1/inbox/tags', { method: 'POST', body, schema: InboxTagSchema }),
    onSuccess: () => qc.invalidateQueries({ queryKey: inboxKeys.tags }),
  })
}

export function useDeleteInboxTag() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(`/api/v1/inbox/tags/${id}`, { method: 'DELETE' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: inboxKeys.tags }),
  })
}

export function useSaveInboxCannedReply() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id?: number; body: InboxCannedReplyWrite }) => id
      ? $api(`/api/v1/inbox/canned-replies/${id}`, { method: 'PATCH', body, schema: InboxCannedReplySchema })
      : $api('/api/v1/inbox/canned-replies', { method: 'POST', body, schema: InboxCannedReplySchema }),
    onSuccess: () => qc.invalidateQueries({ queryKey: inboxKeys.canned }),
  })
}

export function useDeleteInboxCannedReply() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(`/api/v1/inbox/canned-replies/${id}`, { method: 'DELETE' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: inboxKeys.canned }),
  })
}

export function useInboxChannels(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: inboxSettingsKeys.channels,
    enabled,
    queryFn: () => $api('/api/v1/inbox/channels', { schema: InboxChannelListSchema }),
  })
}

/** The webhook deliveries of one channel in one state, newest first; the failed ones are those an operator may re-run. */
export function useInboxChannelEvents(channelId: MaybeRefOrGetter<number | undefined>, state: MaybeRefOrGetter<InboxEventState> = 'failed') {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => [...inboxSettingsKeys.channelEvents(toValue(channelId) ?? 0), toValue(state)] as const),
    enabled: computed(() => !!toValue(channelId)),
    retry: false,
    queryFn: () => $api(`/api/v1/inbox/channels/${toValue(channelId)}/events`, { query: { state: toValue(state) }, schema: InboxEventListSchema }),
  })
}

/** Give one failed delivery a fresh set of attempts; its stored messages are skipped, so nothing is applied twice. Every state list of the channel reloads, because the delivery moves to pending. */
export function useRetryInboxEvent(channelId: () => number) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (eventId: number) => $api(`/api/v1/inbox/events/${eventId}/retry`, { method: 'POST', schema: InboxEventSchema }),
    onSuccess: () => qc.invalidateQueries({ queryKey: inboxSettingsKeys.channelEvents(channelId()) }),
  })
}

/** The channels a templates, forms or automation manager may work on: a minimal reference list, without channel administration. */
export function useInboxChannelWork(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: inboxSettingsKeys.workChannels,
    enabled,
    retry: false,
    queryFn: () => $api('/api/v1/inbox/channels/work', { schema: InboxChannelWorkListSchema }),
  })
}

/** The company's accounts a channel of this kind may run on (not disabled); readable with the channels capability alone. */
export function useInboxChannelAccounts(kind: MaybeRefOrGetter<InboxChannelKind>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inboxSettingsKeys.channelAccounts(toValue(kind))),
    enabled,
    retry: false,
    queryFn: () => $api('/api/v1/inbox/channels/accounts', { query: { kind: toValue(kind) }, schema: InboxChannelAccountListSchema }),
  })
}

export function useInboxChannel(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inboxSettingsKeys.channel(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    retry: false,
    queryFn: () => $api(`/api/v1/inbox/channels/${toValue(id)}`, { schema: InboxChannelSchema }),
  })
}

export function useCreateInboxChannel() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: InboxChannelCreate) => $api('/api/v1/inbox/channels', { method: 'POST', body, schema: InboxChannelSchema }),
    onSuccess: () => qc.invalidateQueries({ queryKey: inboxSettingsKeys.channels }),
  })
}

export function usePatchInboxChannel(id: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: InboxChannelPatch) => $api(`/api/v1/inbox/channels/${toValue(id)}`, { method: 'PATCH', body, schema: InboxChannelSchema }),
    onSuccess: async (channel) => {
      qc.setQueryData(inboxSettingsKeys.channel(channel.id), channel)
      await qc.invalidateQueries({ queryKey: inboxSettingsKeys.channels })
      if (channel.connection.provider === 'twilio') {
        await Promise.all([
          qc.invalidateQueries({ queryKey: inboxSettingsKeys.workChannels }),
          qc.invalidateQueries({ queryKey: inboxSettingsKeys.channelRef(channel.id) }),
          qc.invalidateQueries({ queryKey: ['inbox', 'conversations'] }),
          qc.invalidateQueries({ queryKey: ['inbox', 'conversation'] }),
        ])
      }
    },
  })
}

export function useDeleteInboxChannel() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(`/api/v1/inbox/channels/${id}`, { method: 'DELETE' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: inboxSettingsKeys.channels }),
  })
}

/** The test and the template sync both change what the channel shows (state, last error, templates), so the channel is reloaded. */
export function useTestInboxChannel(id: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => $api(`/api/v1/inbox/channels/${toValue(id)}/test`, { method: 'POST', schema: InboxChannelSchema }),
    onSettled: () => qc.invalidateQueries({ queryKey: inboxKeys.all }),
  })
}

export function useSyncInboxTemplates(id: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => $api(`/api/v1/inbox/channels/${toValue(id)}/templates/sync`, { method: 'POST', schema: InboxTemplateListSchema }),
    onSettled: () => qc.invalidateQueries({ queryKey: inboxKeys.all }),
  })
}

// ---------------------------------------------------------------- templates (settings)
/** A channel's id and name, readable by whoever manages its templates without administering the channel. */
export function useInboxChannelRef(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inboxSettingsKeys.channelRef(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    retry: false,
    queryFn: () => $api(`/api/v1/inbox/channels/${toValue(id)}/ref`, { schema: InboxChannelProviderRefSchema }),
  })
}

export interface InboxTemplateFilters {
  status?: string
  category?: string
  q?: string
  limit?: number
  offset?: number
}

const cleanFilters = (filters: InboxTemplateFilters) => Object.fromEntries(Object.entries(filters).filter(([, value]) => value !== undefined && value !== ''))

/** One channel's templates with any status, for the templates page. */
export function useInboxChannelTemplates(channelId: MaybeRefOrGetter<number | null>, filters: MaybeRefOrGetter<InboxTemplateFilters>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inboxKeys.templateList(toValue(channelId) ?? 0, cleanFilters(toValue(filters)))),
    enabled: computed(() => !!toValue(channelId)),
    retry: false,
    queryFn: () => $api(`/api/v1/inbox/channels/${toValue(channelId)}/templates`, { query: cleanFilters(toValue(filters)), schema: InboxTemplateListSchema }),
  })
}

export function useInboxTemplate(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inboxKeys.template(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    retry: false,
    queryFn: () => $api(`/api/v1/inbox/templates/${toValue(id)}`, { schema: InboxTemplateSchema }),
  })
}

/** Creates a template on the channel (and submits it to Meta), or edits an existing one when `id` is given. */
export function useSaveInboxTemplate(channelId: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id?: number; body: InboxTemplateWrite }) => id
      ? $api(`/api/v1/inbox/templates/${id}`, { method: 'PATCH', body, schema: InboxTemplateSchema })
      : $api(`/api/v1/inbox/channels/${toValue(channelId)}/templates`, { method: 'POST', body, schema: InboxTemplateSchema }),
    onSuccess: async (template) => {
      qc.setQueryData(inboxKeys.template(template.id), template)
      await qc.invalidateQueries({ queryKey: inboxKeys.templates(toValue(channelId)) })
    },
  })
}

export function useDeleteInboxTemplate(channelId: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(`/api/v1/inbox/templates/${id}`, { method: 'DELETE' }),
    onSuccess: async (_, id) => {
      qc.removeQueries({ queryKey: inboxKeys.template(id) })
      await qc.invalidateQueries({ queryKey: inboxKeys.templates(toValue(channelId)) })
    },
  })
}

/** Uploads the sample file of a media header, as base64 JSON; the answer is what the template then references by id. */
export function useUploadInboxTemplateSample(channelId: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  return useMutation({
    mutationFn: async (file: File) => $api(`/api/v1/inbox/channels/${toValue(channelId)}/templates/uploads`, {
      method: 'POST',
      body: { name: file.name, mimetype: file.type || 'application/octet-stream', data: await fileToBase64(file) },
      schema: InboxAttachmentSchema,
    }),
  })
}
