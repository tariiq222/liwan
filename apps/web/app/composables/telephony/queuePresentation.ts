import { useQuery } from '@tanstack/vue-query'
import {
  TelephonyExtensionListSchema,
  TelephonyQueueListSchema,
  TelephonySettingsOptionsSchema,
  TelephonySettingsSchema,
  type TelephonyQueue,
  type TelephonyQueueList,
  type TelephonySettings,
  type TelephonySettingsOptions,
} from '@liwan/contracts'
import { TELEPHONY_EXTENSIONS_KEY } from './linePresentation'

export const TELEPHONY_QUEUES_FEATURE = 'telephony.queues'
export const TELEPHONY_QUEUES_KEY = ['telephony', 'queues'] as const
export const TELEPHONY_SETTINGS_KEY = ['telephony', 'settings'] as const
export const TELEPHONY_OPTIONS_KEY = ['telephony', 'settings', 'options'] as const
export const TELEPHONY_BREAK_REASONS_KEY = ['telephony', 'break-reasons'] as const

/** The shape of a settings draft before the first read answers: a card is drawn only after it, so it is never shown or sent. */
export const UNREAD_TELEPHONY_SETTINGS: TelephonySettings = {
  recordingPolicy: 'off',
  recordingAnnouncement: false,
  recordingRetentionDays: 1,
  queueDefaultStrategy: 'longest_idle',
  queueRingSeconds: 20,
  queueWrapUpSeconds: 10,
  queueDefaultMaxWaitingCallers: 0,
  queueDefaultHoldMusic: 'default',
  abandonedThresholdSeconds: 5,
  agentStatusPolicy: 'both',
  agentAutoUnavailableMissedCalls: 3,
  reportHandleTimeMode: 'talk_plus_wrap_up',
  reportExportPolicy: 'manager',
  monitorAgentNotice: 'none',
}

/** The declared bounds of the numeric fields, used for a key `GET /settings/options` does not list. */
const DECLARED_RANGES = {
  maxWaitSeconds: [10, 7200],
  callbackDelaySeconds: [15, 300],
  noAnswerRetries: [0, 20],
  maxWaitingCallers: [0, 500],
  positionAnnouncementSeconds: [15, 300],
  queueRingSeconds: [5, 120],
  queueWrapUpSeconds: [0, 600],
  queueDefaultMaxWaitingCallers: [0, 500],
  abandonedThresholdSeconds: [0, 120],
  agentAutoUnavailableMissedCalls: [0, 20],
} satisfies Record<string, [number, number]>

export type TelephonyRangeKey = keyof typeof DECLARED_RANGES

export function rangeOf(options: TelephonySettingsOptions | undefined, key: TelephonyRangeKey): { min: number; max: number } {
  const [min, max] = options?.ranges[key] ?? DECLARED_RANGES[key]
  return { min: min!, max: max! }
}

/** A declared default of `GET /settings/options`, or the design's value when the answer does not list the key. */
export function defaultOf<T extends string | number | boolean>(options: TelephonySettingsOptions | undefined, key: string, fallback: T): T {
  const value = options?.defaults[key]
  return typeof value === typeof fallback ? value as T : fallback
}

export function useTelephonySettingsQuery() {
  const { $api } = useApi()
  return useQuery({
    queryKey: TELEPHONY_SETTINGS_KEY,
    queryFn: ({ signal }) => $api('/api/v1/telephony/settings', { schema: TelephonySettingsSchema, signal }),
  })
}

export function useTelephonyOptionsQuery() {
  const { $api } = useApi()
  return useQuery({
    queryKey: TELEPHONY_OPTIONS_KEY,
    queryFn: ({ signal }) => $api('/api/v1/telephony/settings/options', { schema: TelephonySettingsOptionsSchema, signal }),
  })
}

export function useTelephonyExtensionsQuery() {
  const { $api } = useApi()
  return useQuery({
    queryKey: TELEPHONY_EXTENSIONS_KEY,
    queryFn: ({ signal }) => $api('/api/v1/telephony/extensions', { schema: TelephonyExtensionListSchema, signal }),
  })
}

/** The company's queues. `enabled` keeps a tenant without the queues feature from asking for them. */
export function useTelephonyQueuesQuery(enabled?: { readonly value: boolean }) {
  const { $api } = useApi()
  return useQuery({
    queryKey: TELEPHONY_QUEUES_KEY,
    ...(enabled ? { enabled: computed(() => enabled.value) } : {}),
    queryFn: ({ signal }) => $api('/api/v1/telephony/queues', { schema: TelephonyQueueListSchema, signal }),
  })
}

export function upsertQueueInList(current: TelephonyQueueList | undefined, queue: TelephonyQueue): TelephonyQueueList {
  const base = current ?? { items: [], total: 0 }
  const exists = base.items.some(item => item.id === queue.id)
  return {
    items: exists ? base.items.map(item => (item.id === queue.id ? queue : item)) : [...base.items, queue],
    total: exists ? base.total : base.total + 1,
  }
}

export function removeQueueFromList(current: TelephonyQueueList | undefined, queueId: number): TelephonyQueueList {
  if (!current) return { items: [], total: 0 }
  const items = current.items.filter(item => item.id !== queueId)
  return { items, total: current.total - (current.items.length - items.length) }
}
