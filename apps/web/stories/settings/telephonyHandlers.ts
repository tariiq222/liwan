import type { TelephonyBusinessHours, TelephonyBusinessHoursWrite, TelephonyBreakReason, TelephonyExtension, TelephonyQueue, TelephonySettings, TelephonySettingsOptions } from '@liwan/contracts'
import { http, HttpResponse } from 'msw'

export const telephonyExtensions: TelephonyExtension[] = [
  { id: 10, number: '1001', user: { id: 7, name: 'أحمد السالم' }, active: true },
  { id: 11, number: '1002', user: { id: 8, name: 'نورة العتيبي' }, active: true },
  { id: 12, number: '1003', user: null, active: true },
]

const hangup = { type: 'hangup' as const, extension: null, queue: null, announcement: null, number: null }

export const telephonyQueues: TelephonyQueue[] = [
  {
    id: 8, name: 'خدمة العملاء', number: '6000', companyId: 1, active: true, strategy: 'longest_idle',
    maxWaitSeconds: 300, noAnswerRetries: 3, maxWaitingCallers: 0, holdMusic: 'default',
    positionAnnouncement: true, waitTimeAnnouncement: false, positionAnnouncementSeconds: 45, recording: 'policy',
    callbackEnabled: false, callbackDelaySeconds: 30, callbackPromptId: null, noAnswerDestination: hangup,
    members: [
      { extension: { id: 10, number: '1001', userName: 'أحمد السالم' }, position: 1 },
      { extension: { id: 11, number: '1002', userName: 'نورة العتيبي' }, position: 2 },
    ],
  },
  {
    id: 9, name: 'المبيعات', number: '6001', companyId: 1, active: false, strategy: 'ring_all',
    maxWaitSeconds: 120, noAnswerRetries: 1, maxWaitingCallers: 10, holdMusic: 'ringback',
    positionAnnouncement: false, waitTimeAnnouncement: false, positionAnnouncementSeconds: 45, recording: 'never',
    callbackEnabled: false, callbackDelaySeconds: 30, callbackPromptId: null,
    noAnswerDestination: { ...hangup, type: 'queue', queue: { id: 8, name: 'خدمة العملاء' } },
    members: [],
  },
]

export const telephonyBreakReasons: TelephonyBreakReason[] = [
  { id: 1, name: 'صلاة', active: true, sequence: 10 },
  { id: 2, name: 'غداء', active: true, sequence: 20 },
  { id: 3, name: 'تدريب', active: false, sequence: 30 },
]

export const telephonyBusinessHours: TelephonyBusinessHours = {
  timezone: 'Asia/Riyadh',
  weekly: [{ day: 0, startMinute: 540, endMinute: 1020 }],
  exceptions: [{ date: '2026-12-25', windows: [] }],
  closedDestination: { ...hangup, type: 'announcement', announcement: 'closed' },
}

const settings: TelephonySettings = {
  recordingPolicy: 'always',
  recordingAnnouncement: true,
  recordingRetentionDays: 90,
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

const options: TelephonySettingsOptions = {
  enums: {
    strategy: ['ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls'],
    holdMusic: ['default', 'ringback', 'silence'],
    agentStatusPolicy: ['agent', 'supervisor', 'both'],
    recording: ['policy', 'never'],
    destinationType: ['extension', 'queue', 'announcement', 'external', 'hangup'],
    announcement: ['unavailable', 'try_later', 'closed'],
    reportHandleTimeMode: ['talk', 'talk_plus_wrap_up'],
    reportExportPolicy: ['manager', 'supervisor'],
    monitorAgentNotice: ['none', 'indicator'],
  },
  defaults: { waitTimeAnnouncement: false, positionAnnouncementSeconds: 45 },
  ranges: { positionAnnouncementSeconds: [15, 300] },
}

const list = <T>(items: T[]) => ({ items, total: items.length })

/** The MSW handlers of the telephony queue settings, one scenario per story. Nothing here is runtime code. */
export function telephonyHandlers(scenario: { queues?: TelephonyQueue[]; breakReasons?: TelephonyBreakReason[]; failure?: boolean } = {}) {
  const read = (body: object) => () => (scenario.failure
    ? HttpResponse.json({ code: 'server_error', message: 'تعذر التحميل' }, { status: 500 })
    : HttpResponse.json(body as Record<string, unknown>))
  return {
    msw: { handlers: { telephony: [
      http.get('/api/v1/telephony/prompts', read(list([{ id: 4, name: 'Consent recording', durationMs: 18000 }]))),
      http.get('/api/v1/telephony/business-hours', read(telephonyBusinessHours)),
      http.post('/api/v1/telephony/business-hours/disable', () => HttpResponse.json({ ...telephonyBusinessHours, closedDestination: null })),
      http.put('/api/v1/telephony/business-hours', async ({ request }) => {
        const values = await request.json() as TelephonyBusinessHoursWrite
        const destination = values.closedDestination
        const extension = telephonyExtensions.find(item => item.id === destination?.extensionId)
        const queue = telephonyQueues.find(item => item.id === destination?.queueId)
        return HttpResponse.json({ ...values, closedDestination: destination ? {
          ...hangup, type: destination.type,
          extension: extension ? { id: extension.id, number: extension.number, userName: extension.user?.name ?? null } : null,
          queue: queue ? { id: queue.id, name: queue.name } : null,
          announcement: destination.announcement ?? null,
        } : null })
      }),
      http.get('/api/v1/telephony/queues', read(list(scenario.queues ?? telephonyQueues))),
      http.get('/api/v1/telephony/extensions', read(list(telephonyExtensions))),
      http.get('/api/v1/telephony/settings', read(settings)),
      http.get('/api/v1/telephony/settings/options', read(options)),
      http.get('/api/v1/telephony/break-reasons', read(list(scenario.breakReasons ?? telephonyBreakReasons))),
      http.patch('/api/v1/telephony/settings', async ({ request }) => HttpResponse.json({ ...settings, ...await request.json() as object })),
      http.post('/api/v1/telephony/queues', () => HttpResponse.json(telephonyQueues[0], { status: 201 })),
      http.patch('/api/v1/telephony/queues/:id', () => HttpResponse.json(telephonyQueues[0])),
      http.post('/api/v1/telephony/break-reasons', () => HttpResponse.json(telephonyBreakReasons[0], { status: 201 })),
      http.patch('/api/v1/telephony/break-reasons/:id', () => HttpResponse.json(telephonyBreakReasons[0])),
      http.delete('/api/v1/telephony/break-reasons/:id', ({ params }) => HttpResponse.json({ deleted: true, id: Number(params.id) })),
    ] } },
  }
}
