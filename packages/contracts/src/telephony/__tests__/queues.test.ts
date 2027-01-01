import {
  TelephonyAgentListSchema,
  TelephonyAgentSchema,
  TelephonyAgentStatusWriteSchema,
  TelephonyBreakReasonDeleteSchema,
  TelephonyBreakReasonListSchema,
  TelephonyBreakReasonSchema,
  TelephonyDestinationSchema,
  TelephonyDestinationWriteSchema,
  TelephonyQueueDeleteSchema,
  TelephonyQueueListSchema,
  TelephonyQueueSchema,
  TelephonyQueueWriteSchema,
  TelephonySettingsOptionsSchema,
  TelephonySettingsSchema,
} from '../index'

const EXTENSION = { id: 2, number: '1001', userName: 'Agent' }
const NOWHERE = { extension: null, queue: null, announcement: null, number: null }
const HANGUP = { ...NOWHERE, type: 'hangup' }

const DESTINATIONS = [
  { ...NOWHERE, type: 'extension', extension: EXTENSION },
  { ...NOWHERE, type: 'queue', queue: { id: 8, name: 'Support' } },
  { ...NOWHERE, type: 'announcement', announcement: 'try_later' },
  { ...NOWHERE, type: 'external', number: '+966500000000' },
  HANGUP,
]

const QUEUE = {
  id: 8,
  name: 'Support',
  number: '6000',
  companyId: 1,
  active: true,
  strategy: 'longest_idle',
  maxWaitSeconds: 300,
  noAnswerRetries: 3,
  maxWaitingCallers: 0,
  holdMusic: 'default',
  positionAnnouncement: false,
  waitTimeAnnouncement: false,
  positionAnnouncementSeconds: 45,
  recording: 'policy',
  callbackEnabled: false,
  callbackDelaySeconds: 30,
  callbackPromptId: null,
  noAnswerDestination: HANGUP,
  members: [{ extension: EXTENSION, position: 1 }],
}

const BREAK_REASON = { id: 1, name: 'Lunch', active: true, sequence: 10 }

const AGENT = {
  extension: EXTENSION,
  user: { id: 3, name: 'Agent' },
  status: 'break',
  breakReason: { id: 1, name: 'Lunch' },
  statusChangedAt: '2026-11-25T09:00:00Z',
  autoReason: null,
  deviceRegistered: true,
  queues: [{ id: 8, name: 'Support' }],
}

const SETTINGS = {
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

const OPTIONS = {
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
  defaults: { queueDefaultStrategy: 'longest_idle', queueRingSeconds: 20 },
  ranges: { queueRingSeconds: [5, 120] },
}

describe('TelephonyDestinationSchema', () => {
  it('accepts each type with its own member set', () => {
    for (const destination of DESTINATIONS) {
      expect(TelephonyDestinationSchema.parse(destination)).toEqual(destination)
    }
  })

  it('rejects a missing, mismatched or second member and unknown values', () => {
    for (const bad of [
      { ...NOWHERE, type: 'extension' },
      { ...NOWHERE, type: 'queue', extension: EXTENSION },
      { ...NOWHERE, type: 'hangup', number: '+966500000000' },
      { ...NOWHERE, type: 'extension', extension: EXTENSION, announcement: 'closed' },
      { ...NOWHERE, type: 'announcement', announcement: 'busy' },
      { ...NOWHERE, type: 'external', number: '0500000000' },
      { ...NOWHERE, type: 'voicemail' },
      { type: 'hangup' },
      { ...HANGUP, extra: 1 },
    ]) {
      expect(() => TelephonyDestinationSchema.parse(bad)).toThrow()
    }
  })

  it('takes the write form with exactly the matching target', () => {
    for (const write of [
      { type: 'extension', extensionId: 2 },
      { type: 'queue', queueId: 8 },
      { type: 'announcement', announcement: 'closed' },
      { type: 'external', number: '+966500000000' },
      { type: 'hangup' },
    ]) {
      expect(TelephonyDestinationWriteSchema.parse(write)).toEqual(write)
    }
    for (const bad of [
      { type: 'extension' },
      { type: 'extension', queueId: 8 },
      { type: 'queue', queueId: 8, extensionId: 2 },
      { type: 'hangup', announcement: 'closed' },
      { type: 'queue', queueId: 0 },
      { type: 'hangup', extra: 1 },
    ]) {
      expect(() => TelephonyDestinationWriteSchema.parse(bad)).toThrow()
    }
  })
})

describe('TelephonyQueueSchema', () => {
  it.each(['ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls'])('accepts %s in queue writes and company defaults', (strategy) => {
    expect(TelephonyQueueSchema.parse({ ...QUEUE, strategy }).strategy).toBe(strategy)
    expect(TelephonyQueueWriteSchema.parse({ strategy })).toEqual({ strategy })
    expect(TelephonySettingsSchema.parse({ ...SETTINGS, queueDefaultStrategy: strategy }).queueDefaultStrategy).toBe(strategy)
  })

  it('accepts a queue, its list and its delete confirmation', () => {
    expect(TelephonyQueueSchema.parse(QUEUE)).toEqual(QUEUE)
    expect(TelephonyQueueListSchema.parse({ items: [QUEUE], total: 1 }).total).toBe(1)
    expect(TelephonyQueueDeleteSchema.parse({ deleted: true, id: 8 })).toEqual({ deleted: true, id: 8 })
    expect(() => TelephonyQueueDeleteSchema.parse({ deleted: false, id: 8 })).toThrow()
    expect(() => TelephonyQueueListSchema.parse({ items: [QUEUE] })).toThrow()
  })

  it('rejects values outside the declared enums and ranges', () => {
    for (const change of [
      { name: '' },
      { name: 'a'.repeat(81) },
      { number: '1' },
      { strategy: 'unknown' },
      { maxWaitSeconds: 9 },
      { maxWaitSeconds: 7201 },
      { noAnswerRetries: 21 },
      { maxWaitingCallers: -1 },
      { maxWaitingCallers: 501 },
      { holdMusic: 'radio' },
      { positionAnnouncementSeconds: 14 },
      { positionAnnouncementSeconds: 301 },
      { recording: 'always' },
      { noAnswerDestination: null },
      { members: [{ extension: EXTENSION, position: 0 }] },
      { extra: 1 },
    ]) {
      expect(() => TelephonyQueueSchema.parse({ ...QUEUE, ...change })).toThrow()
    }
  })

  it('validates callback policy without accepting an alternate caller number', () => {
    expect(TelephonyQueueSchema.parse({ ...QUEUE, callbackEnabled: true, callbackPromptId: 9 }).callbackEnabled).toBe(true)
    for (const change of [{ callbackDelaySeconds: 14 }, { callbackDelaySeconds: 301 }, { callbackPromptId: 0 }, { callbackEnabled: true }, { callbackEnabled: true, callbackPromptId: 9, callbackDelaySeconds: 300 }]) {
      expect(() => TelephonyQueueSchema.parse({ ...QUEUE, ...change })).toThrow()
    }
    expect(() => TelephonyQueueWriteSchema.parse({ callbackNumber: '+966500000077' })).toThrow()
    expect(TelephonyQueueWriteSchema.parse({ callbackEnabled: false })).toEqual({ callbackEnabled: false })
  })

  it('accepts opt-in wait estimates with the shared interval and rejects untyped flags', () => {
    expect(TelephonyQueueSchema.parse({ ...QUEUE, waitTimeAnnouncement: true, positionAnnouncement: false }).waitTimeAnnouncement).toBe(true)
    expect(TelephonyQueueWriteSchema.parse({ waitTimeAnnouncement: false })).toEqual({ waitTimeAnnouncement: false })
    for (const value of [1, 'true', null]) {
      expect(() => TelephonyQueueWriteSchema.parse({ waitTimeAnnouncement: value })).toThrow()
    }
    expect(TelephonyQueueWriteSchema.parse({})).toEqual({})
  })

  it('takes a partial write with ids in place of records', () => {
    const write = { name: 'Support', number: '6000', noAnswerDestination: { type: 'queue', queueId: 9 }, members: [{ extensionId: 2, position: 1 }] }
    expect(TelephonyQueueWriteSchema.parse(write)).toEqual(write)
    expect(TelephonyQueueWriteSchema.parse({ active: false })).toEqual({ active: false })
    for (const bad of [{ id: 8 }, { companyId: 1 }, { maxWaitSeconds: 9 }, { noAnswerDestination: HANGUP }, { members: QUEUE.members }]) {
      expect(() => TelephonyQueueWriteSchema.parse(bad)).toThrow()
    }
  })
})

describe('the break reason and agent shapes', () => {
  it('parses a break reason and its list, and bounds the name', () => {
    expect(TelephonyBreakReasonSchema.parse(BREAK_REASON)).toEqual(BREAK_REASON)
    expect(TelephonyBreakReasonListSchema.parse({ items: [BREAK_REASON], total: 1 }).total).toBe(1)
    expect(TelephonyBreakReasonDeleteSchema.parse({ deleted: true, id: 8 })).toEqual({ deleted: true, id: 8 })
    expect(() => TelephonyBreakReasonDeleteSchema.parse({ deleted: false, id: 8 })).toThrow()
    for (const change of [{ name: '' }, { name: 'a'.repeat(61) }, { sequence: 1.5 }, { extra: 1 }]) {
      expect(() => TelephonyBreakReasonSchema.parse({ ...BREAK_REASON, ...change })).toThrow()
    }
  })

  it('parses an agent and its list, with an unknown device and an automatic break', () => {
    expect(TelephonyAgentSchema.parse(AGENT)).toEqual(AGENT)
    const unknown = { ...AGENT, user: null, breakReason: null, autoReason: 'missed_calls', deviceRegistered: null, queues: [] }
    expect(TelephonyAgentSchema.parse(unknown)).toEqual(unknown)
    expect(TelephonyAgentListSchema.parse({ items: [AGENT], total: 1 }).total).toBe(1)
    for (const change of [{ status: 'busy' }, { autoReason: 'manual' }, { statusChangedAt: null }, { deviceRegistered: 'yes' }, { extra: 1 }]) {
      expect(() => TelephonyAgentSchema.parse({ ...AGENT, ...change })).toThrow()
    }
  })

  it('takes a break reason only with a break', () => {
    for (const write of [{ status: 'available' }, { status: 'offline' }, { status: 'break' }, { status: 'break', breakReasonId: 1 }]) {
      expect(TelephonyAgentStatusWriteSchema.parse(write)).toEqual(write)
    }
    for (const bad of [{ status: 'available', breakReasonId: 1 }, { status: 'offline', breakReasonId: 1 }, { status: 'busy' }, {}]) {
      expect(() => TelephonyAgentStatusWriteSchema.parse(bad)).toThrow()
    }
  })
})

describe('TelephonySettingsSchema', () => {
  it('accepts the settings and both ends of every range', () => {
    expect(TelephonySettingsSchema.parse(SETTINGS)).toEqual(SETTINGS)
    for (const change of [
      { recordingPolicy: 'off', recordingAnnouncement: false },
      { reportHandleTimeMode: 'talk', reportExportPolicy: 'supervisor', monitorAgentNotice: 'indicator' },
      { recordingRetentionDays: 1, queueRingSeconds: 5, queueWrapUpSeconds: 0, abandonedThresholdSeconds: 0, agentAutoUnavailableMissedCalls: 0 },
      { recordingRetentionDays: 3650, queueRingSeconds: 120, queueWrapUpSeconds: 600, queueDefaultMaxWaitingCallers: 500, abandonedThresholdSeconds: 120, agentAutoUnavailableMissedCalls: 20 },
    ]) {
      expect(() => TelephonySettingsSchema.parse({ ...SETTINGS, ...change })).not.toThrow()
    }
  })

  it('rejects unknown choices, non-boolean flags and out-of-range numbers', () => {
    for (const change of [
      { recordingPolicy: 'internal' },
      { recordingAnnouncement: 'true' },
      { recordingRetentionDays: 0 },
      { recordingRetentionDays: 3651 },
      { recordingRetentionDays: 30.5 },
      { queueDefaultStrategy: 'unknown' },
      { queueRingSeconds: 4 },
      { queueRingSeconds: 121 },
      { queueWrapUpSeconds: 601 },
      { queueDefaultMaxWaitingCallers: 501 },
      { queueDefaultHoldMusic: 'radio' },
      { abandonedThresholdSeconds: 121 },
      { agentStatusPolicy: 'nobody' },
      { agentAutoUnavailableMissedCalls: 21 },
      { reportHandleTimeMode: 'wrap_up' },
      { reportExportPolicy: 'agent' },
      { monitorAgentNotice: 'beep' },
    ]) {
      expect(() => TelephonySettingsSchema.parse({ ...SETTINGS, ...change })).toThrow()
    }
  })

  it('rejects a missing field and an extra key', () => {
    for (const field of Object.keys(SETTINGS)) {
      const without: Record<string, unknown> = { ...SETTINGS }
      delete without[field]
      expect(() => TelephonySettingsSchema.parse(without)).toThrow()
    }
    expect(() => TelephonySettingsSchema.parse({ ...SETTINGS, extra: 1 })).toThrow()
  })
})

describe('TelephonySettingsOptionsSchema', () => {
  it('accepts the choices, defaults and ranges', () => {
    expect(TelephonySettingsOptionsSchema.parse(OPTIONS)).toEqual(OPTIONS)
  })

  it('rejects an unknown choice, a missing list, a malformed range and an extra key', () => {
    const { announcement: _dropped, ...enums } = OPTIONS.enums
    for (const change of [
      { enums },
      { enums: { ...OPTIONS.enums, strategy: ['unknown'] } },
      { ranges: { queueRingSeconds: [5] } },
      { ranges: { queueRingSeconds: [5, 60, 120] } },
      { defaults: null },
      { extra: 1 },
    ]) {
      expect(() => TelephonySettingsOptionsSchema.parse({ ...OPTIONS, ...change })).toThrow()
    }
  })
})
