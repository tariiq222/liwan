import {
  TelephonyCallDetailSchema,
  TelephonyCallListSchema,
  TelephonyCallSchema,
  TelephonyEventSchema,
  TelephonyExtensionListSchema,
  TelephonyExtensionSchema,
  TelephonyIceServerSchema,
  TelephonyLineDeleteSchema,
  TelephonyLineHostInfoSchema,
  TelephonyLineKindSchema,
  TelephonyExtensionRefSchema,
  TelephonyLineListSchema,
  TelephonyLineNumberSchema,
  TelephonyLineNumberWriteSchema,
  TelephonyLineProvisioningSchema,
  TelephonyLineSchema,
  TelephonyLineStateSchema,
  TelephonyLineWriteSchema,
  TelephonyLookupSchema,
  TelephonyRecordingLinkSchema,
  TelephonyRemoteExtensionRangeSchema,
  TelephonySessionRevokeSchema,
  TelephonySessionSchema,
} from '../index'

const CALL = {
  id: 7,
  linkedid: '1764049999.7',
  direction: 'out',
  state: 'ended',
  remoteNumber: '+966500000000',
  partner: { id: 4, name: 'Acme Trading' },
  user: { id: 3, name: 'Agent' },
  extension: { id: 2, name: '1001' },
  startedAt: '2026-11-25T09:00:00Z',
  answeredAt: '2026-11-25T09:00:05Z',
  endedAt: '2026-11-25T09:01:00Z',
  durationSeconds: 55,
  recordingState: 'available',
  companyId: 1,
  line: { id: 5, name: 'Provider trunk' },
  queue: { id: 8, name: 'Support' },
  waitSeconds: 12,
  abandoned: false,
}

const EXTENSION = { id: 2, number: '1001', user: { id: 3, name: 'Agent' }, active: true }

const LINE = {
  id: 5,
  name: 'Provider trunk',
  kind: 'sip_trunk',
  mode: 'a',
  authMethod: 'credentials',
  providerHost: 'sip.provider.example',
  providerPort: 5060,
  authUsername: 'provider-user',
  numbers: [
    {
      number: '+966112223334',
      followBusinessHours: false,
      destination: {
        type: 'extension',
        extension: { id: 2, number: '1001', userName: 'Agent' },
        queue: null,
        announcement: null,
        number: null,
      },
    },
  ],
  remoteExtensionRanges: [],
  outboundFormat: '0',
  callerId: '+966112223334',
  maxConcurrent: 10,
  state: 'connected',
  stateDetail: null,
  lastTestedAt: '2026-11-25T09:00:00Z',
  isDefaultOutbound: true,
}

const PROVISIONING = {
  deviceUsername: 'gw-device-5',
  devicePassword: 'one-time-generated-secret',
  sipHost: 'acme.pbx.liwan.test',
  sipPort: 5060,
}

const HOST_INFO = {
  agentConfigured: true,
  staticAddress: '198.51.100.24',
  sipHost: 'acme.pbx.liwan.test',
  sipPort: 5060,
}

const RECORDING_LINK = {
  url: 'https://recordings.test/pbx/recordings/eyJjYWxsIjoiMSJ9.abcdef',
  expiresInSeconds: 60,
}

const EVENT = {
  event_id: '6f1c9d3a-4b7e-4c1a-9f2d-8e5b7a0c3d14',
  database: 'liwan_acme',
  occurred_at: '2026-11-25T09:00:05.123000Z',
  source: 'esl',
  reconciled: false,
  call: {
    linkedid: '1764049999.7',
    uniqueid: '1764049999.7',
    channel: 'PJSIP/1001-00000007',
    direction: 'in',
    caller_number: '966500000000',
    connected_number: '1001',
    dialed_exten: '1001',
    state: 'answered',
    started_at: '2026-11-25T09:00:00.000000Z',
    answered_at: '2026-11-25T09:00:05.123000Z',
    ended_at: null,
    line_id: 5,
    queue_id: 8,
    wait_seconds: 5,
    queue_outcome: 'answered',
  },
}

const { call: _eventCall, ...ENVELOPE } = EVENT
const AGENT_EVENT = {
  ...ENVELOPE,
  agent: { extension: '1001', status: 'break', auto_reason: 'missed_calls', changed_at: '2026-11-25T09:00:05Z' },
}

describe('TelephonyCallSchema', () => {
  it('accepts a finished call, its detail shape and the list envelope', () => {
    expect(TelephonyCallSchema.parse(CALL)).toEqual(CALL)
    expect(TelephonyCallDetailSchema.parse({ ...CALL, canListen: true })).toEqual({ ...CALL, canListen: true })
    expect(TelephonyCallListSchema.parse({ items: [CALL], total: 1 }).total).toBe(1)
  })

  it('accepts a call still running and an internal call without a remote number', () => {
    const running = { ...CALL, state: 'answered', endedAt: null, durationSeconds: null, recordingState: 'none' }
    expect(TelephonyCallSchema.parse(running).durationSeconds).toBeNull()
    expect(TelephonyCallSchema.parse({ ...CALL, direction: 'internal', remoteNumber: null }).remoteNumber).toBeNull()
    expect(TelephonyCallSchema.parse({ ...CALL, partner: null, user: null, extension: null }).partner).toBeNull()
  })

  it('rejects a negative duration, a non-E.164 number and an unknown state', () => {
    expect(() => TelephonyCallSchema.parse({ ...CALL, durationSeconds: -1 })).toThrow()
    for (const number of ['0500000000', '966500000000', '+9665', 'not-a-number']) {
      expect(() => TelephonyCallSchema.parse({ ...CALL, remoteNumber: number })).toThrow()
    }
    expect(() => TelephonyCallSchema.parse({ ...CALL, state: 'in_progress' })).toThrow()
    for (const recordingState of ['pending', 'deleted']) {
      expect(() => TelephonyCallSchema.parse({ ...CALL, recordingState })).toThrow()
    }
  })

  it('rejects a datetime that is not an ISO UTC string with a Z', () => {
    for (const bad of ['2026-11-25', '2026-11-25 09:00:00', '2026-11-25T09:00:00+03:00', 'now']) {
      expect(() => TelephonyCallSchema.parse({ ...CALL, startedAt: bad })).toThrow()
    }
    expect(TelephonyCallSchema.parse({ ...CALL, startedAt: '2026-11-25T09:00:00.123Z' }).startedAt).toContain('.123')
  })

  it('takes a call outside any line or queue, and rejects a bad wait or abandoned flag', () => {
    expect(TelephonyCallSchema.parse({ ...CALL, line: null, queue: null, waitSeconds: null }).queue).toBeNull()
    for (const waitSeconds of [-1, 1.5, '5']) {
      expect(() => TelephonyCallSchema.parse({ ...CALL, waitSeconds })).toThrow()
    }
    expect(() => TelephonyCallSchema.parse({ ...CALL, abandoned: null })).toThrow()
    for (const field of ['line', 'queue', 'waitSeconds', 'abandoned'] as const) {
      const { [field]: _dropped, ...without } = CALL
      expect(() => TelephonyCallSchema.parse(without)).toThrow()
    }
  })

  it('rejects an extra key', () => {
    expect(() => TelephonyCallSchema.parse({ ...CALL, password: 'x' })).toThrow()
    expect(() => TelephonyCallDetailSchema.parse({ ...CALL, canListen: false, extra: 1 })).toThrow()
    expect(() => TelephonyCallListSchema.parse({ items: [CALL], total: 1, next: 2 })).toThrow()
  })
})

describe('TelephonyRecordingLinkSchema', () => {
  it('accepts a signed recording URL and positive lifetime in seconds', () => {
    expect(TelephonyRecordingLinkSchema.parse(RECORDING_LINK)).toEqual(RECORDING_LINK)
  })

  it('rejects an invalid URL, non-positive lifetime and extra keys', () => {
    expect(() => TelephonyRecordingLinkSchema.parse({ ...RECORDING_LINK, url: '/pbx/recordings/x' })).toThrow()
    expect(() => TelephonyRecordingLinkSchema.parse({ ...RECORDING_LINK, url: '' })).toThrow()
    expect(() => TelephonyRecordingLinkSchema.parse({ ...RECORDING_LINK, expiresInSeconds: 0 })).toThrow()
    expect(() => TelephonyRecordingLinkSchema.parse({ ...RECORDING_LINK, expiresInSeconds: -5 })).toThrow()
    expect(() => TelephonyRecordingLinkSchema.parse({ ...RECORDING_LINK, expiresInSeconds: 1.5 })).toThrow()
    expect(() => TelephonyRecordingLinkSchema.parse({ ...RECORDING_LINK, extra: true })).toThrow()
  })
})

describe('the extension and line shapes', () => {
  it('parses an assigned or unassigned extension and its list', () => {
    expect(TelephonyExtensionSchema.parse(EXTENSION)).toEqual(EXTENSION)
    expect(TelephonyExtensionSchema.parse({ ...EXTENSION, user: null }).user).toBeNull()
    expect(TelephonyExtensionListSchema.parse({ items: [EXTENSION], total: 1 }).total).toBe(1)
    expect(() => TelephonyExtensionSchema.parse({ ...EXTENSION, number: '10-01' })).toThrow()
    expect(() => TelephonyExtensionSchema.parse({ ...EXTENSION, password: 'x' })).toThrow()
  })

  it('parses a line and its list, supports nullable fields and routed DIDs, and never takes a password', () => {
    expect(TelephonyLineSchema.parse(LINE)).toEqual(LINE)
    for (const state of ['untested', 'connected', 'unregistered', 'failed'] as const) {
      expect(TelephonyLineStateSchema.parse(state)).toBe(state)
      expect(TelephonyLineSchema.parse({ ...LINE, state }).state).toBe(state)
    }
    expect(TelephonyLineSchema.parse({
      ...LINE,
      kind: 'analog_gateway',
      mode: 'b',
      providerHost: null,
      authUsername: null,
      numbers: [],
      outboundFormat: null,
      callerId: null,
      state: 'untested',
      stateDetail: null,
      lastTestedAt: null,
      isDefaultOutbound: false,
    }).providerHost).toBeNull()
    expect(TelephonyLineSchema.parse({
      ...LINE,
      kind: 'mobile_gateway',
      mode: 'b',
      providerHost: '192.0.2.10',
      numbers: [{ number: '+966112223334', destination: null, followBusinessHours: false }],
      state: 'failed',
      stateDetail: '403 Forbidden',
    }).stateDetail).toBe('403 Forbidden')
    expect(TelephonyLineSchema.parse({ ...LINE, providerHost: 'SIP.Provider.Example' }).providerHost).toBe('SIP.Provider.Example')
    expect(TelephonyExtensionRefSchema.parse({ id: 2, number: '1001', userName: null }).userName).toBeNull()
    expect(TelephonyLineListSchema.parse({ items: [LINE], total: 1 }).total).toBe(1)

    expect(() => TelephonyLineSchema.parse({ ...LINE, password: 'x' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, state: 'registered' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, provisioning: PROVISIONING })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, provider: { host: 'sip.provider.example', port: 5060 } })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, kind: 'trunk' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, mode: 'mode_a' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, authMethod: 'basic' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, providerHost: '-bad.example' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, providerHost: '' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, providerPort: 70000 })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, authUsername: '' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, outboundFormat: '' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, outboundFormat: '12345678901' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, callerId: '0500000000' })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, numbers: ['+966112223334'] })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, numbers: [{ number: '112223334', destination: null }] })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, numbers: [{ number: '+966112223334', extension: null }] })).toThrow()
    expect(() => TelephonyExtensionRefSchema.parse({ id: 2, number: '1', userName: null })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, maxConcurrent: 0 })).toThrow()
    expect(() => TelephonyLineSchema.parse({ ...LINE, lastTestedAt: '2026-11-25' })).toThrow()
  })

  it('takes a PBX link with the remote extension ranges it reaches, at most fifty', () => {
    expect(TelephonyLineKindSchema.parse('pbx_link')).toBe('pbx_link')
    const range = { first: '101', last: '154' }
    const link = { ...LINE, kind: 'pbx_link', remoteExtensionRanges: [range] }
    expect(TelephonyLineSchema.parse(link)).toEqual(link)
    expect(() => TelephonyLineSchema.parse({ ...link, remoteExtensionRanges: Array(51).fill(range) })).toThrow()
    const { remoteExtensionRanges: _dropped, ...without } = LINE
    expect(() => TelephonyLineSchema.parse(without)).toThrow()
  })

  it('accepts the customer ranges and refuses malformed ones', () => {
    for (const [first, last] of [['101', '154'], ['222', '222'], ['333', '333'], ['444', '444']])
      expect(TelephonyRemoteExtensionRangeSchema.safeParse({ first, last }).success).toBe(true)
    for (const [first, last] of [['99', '101'], ['154', '101'], ['1000000', '1000001'], ['1', '9']])
      expect(TelephonyRemoteExtensionRangeSchema.safeParse({ first, last }).success).toBe(false)
  })

  it('routes a number only to an extension, a queue or nowhere', () => {
    const number = '+966112223334'
    const empty = { extension: null, queue: null, announcement: null, number: null }
    const queue = { ...empty, type: 'queue', queue: { id: 8, name: 'Support' } }
    expect(TelephonyLineNumberSchema.parse({ number, followBusinessHours: false, destination: queue }).destination?.type).toBe('queue')
    for (const destination of [
      { ...empty, type: 'hangup' },
      { ...empty, type: 'announcement', announcement: 'closed' },
      { ...empty, type: 'external', number },
    ]) {
      expect(() => TelephonyLineNumberSchema.parse({ number, followBusinessHours: false, destination })).toThrow()
    }

    for (const destination of [{ type: 'extension', extensionId: 2 }, { type: 'queue', queueId: 8 }, null]) {
      expect(TelephonyLineNumberWriteSchema.parse({ number, destination }).destination).toEqual(destination)
    }
    for (const destination of [{ type: 'hangup' }, { type: 'external', number }, { type: 'queue', extensionId: 2 }]) {
      expect(() => TelephonyLineNumberWriteSchema.parse({ number, destination })).toThrow()
    }
    expect(() => TelephonyLineNumberWriteSchema.parse({ number, extensionId: 2 })).toThrow()
  })

  it('parses line write responses, provisioning, delete confirmations and host info strictly', () => {
    expect(TelephonyLineProvisioningSchema.parse(PROVISIONING)).toEqual(PROVISIONING)
    expect(TelephonyLineWriteSchema.parse({ ...LINE, provisioning: null }).provisioning).toBeNull()
    expect(TelephonyLineWriteSchema.parse({ ...LINE, provisioning: PROVISIONING }).provisioning).toEqual(PROVISIONING)
    expect(() => TelephonyLineWriteSchema.parse({ ...LINE, provisioning: null, password: 'x' })).toThrow()
    expect(() => TelephonyLineWriteSchema.parse({ ...LINE, provisioning: { ...PROVISIONING, extra: 1 } })).toThrow()

    expect(TelephonyLineDeleteSchema.parse({ deleted: true, id: 5 })).toEqual({ deleted: true, id: 5 })
    expect(() => TelephonyLineDeleteSchema.parse({ deleted: false, id: 5 })).toThrow()
    expect(() => TelephonyLineDeleteSchema.parse({ deleted: true, id: 5, extra: true })).toThrow()

    expect(TelephonyLineHostInfoSchema.parse(HOST_INFO)).toEqual(HOST_INFO)
    expect(TelephonyLineHostInfoSchema.parse({
      agentConfigured: false,
      staticAddress: null,
      sipHost: null,
      sipPort: null,
    }).agentConfigured).toBe(false)
    expect(() => TelephonyLineHostInfoSchema.parse({ ...HOST_INFO, sipPort: 70000 })).toThrow()
    expect(() => TelephonyLineHostInfoSchema.parse({ ...HOST_INFO, extra: 1 })).toThrow()
  })
})

describe('TelephonyEventSchema', () => {
  it('accepts the envelope pbx-agent posts, with raw numbers and microseconds', () => {
    expect(TelephonyEventSchema.parse(EVENT)).toEqual(EVENT)
    expect(TelephonyEventSchema.parse({ ...EVENT, source: 'cdr', reconciled: true }).source).toBe('cdr')
    expect(TelephonyEventSchema.parse({ ...EVENT, call: { ...EVENT.call, channel: null, caller_number: null } })).toMatchObject({ call: { channel: null } })
  })

  it('rejects a missing event_id and an unknown or legacy source', () => {
    const { event_id: _id, ...noId } = EVENT
    expect(() => TelephonyEventSchema.parse(noId)).toThrow()
    for (const source of ['ari', 'cel', 'ami']) {
      expect(() => TelephonyEventSchema.parse({ ...EVENT, source })).toThrow()
    }
    expect(() => TelephonyEventSchema.parse({ ...EVENT, event_id: '' })).toThrow()
  })

  it('takes an agent break in place of a call, never both', () => {
    expect(TelephonyEventSchema.parse(AGENT_EVENT)).toEqual(AGENT_EVENT)
    expect(() => TelephonyEventSchema.parse({ ...AGENT_EVENT, call: EVENT.call })).toThrow()
    for (const change of [{ status: 'available' }, { auto_reason: null }, { extension: '1' }, { changed_at: 'now' }, { extra: 1 }]) {
      expect(() => TelephonyEventSchema.parse({ ...ENVELOPE, agent: { ...AGENT_EVENT.agent, ...change } })).toThrow()
    }
  })

  it('an event carries exactly one of call, agent or offer', () => {
    const offer = { extension: '1003', queue_id: 6, outcome: 'missed', offered_at: '2026-12-31T09:00:00Z' }
    expect(TelephonyEventSchema.safeParse({ ...ENVELOPE, offer }).success).toBe(true)
    expect(TelephonyEventSchema.safeParse({ ...ENVELOPE, offer, agent: AGENT_EVENT.agent }).success).toBe(false)
    expect(TelephonyEventSchema.safeParse({ ...ENVELOPE, offer, call: EVENT.call }).success).toBe(false)
    for (const change of [{ outcome: 'answered' }, { extension: '1' }, { queue_id: null }, { offered_at: 'now' }, { extra: 1 }]) {
      expect(TelephonyEventSchema.safeParse({ ...ENVELOPE, offer: { ...offer, ...change } }).success).toBe(false)
    }
  })

  it('takes the queue fields as values or null, and requires them', () => {
    const direct = { ...EVENT, call: { ...EVENT.call, line_id: null, queue_id: null, wait_seconds: null, queue_outcome: null } }
    expect(TelephonyEventSchema.parse(direct)).toEqual(direct)
    for (const queue_outcome of ['abandoned', 'timeout', 'overflow', 'callback_requested']) {
      expect(() => TelephonyEventSchema.parse({ ...EVENT, call: { ...EVENT.call, queue_outcome } })).not.toThrow()
    }
    for (const change of [{ queue_outcome: 'missed' }, { queue_id: 0 }, { line_id: '5' }, { wait_seconds: -1 }]) {
      expect(() => TelephonyEventSchema.parse({ ...EVENT, call: { ...EVENT.call, ...change } })).toThrow()
    }
    const { queue_id: _queueId, ...call } = EVENT.call
    expect(() => TelephonyEventSchema.parse({ ...EVENT, call })).toThrow()
  })

  it('rejects a missing call, an unknown state and an extra key', () => {
    expect(() => TelephonyEventSchema.parse(ENVELOPE)).toThrow()
    expect(() => TelephonyEventSchema.parse({ ...EVENT, call: { ...EVENT.call, state: 'unknown' } })).toThrow()
    expect(() => TelephonyEventSchema.parse({ ...EVENT, extra: 1 })).toThrow()
    expect(() => TelephonyEventSchema.parse({ ...EVENT, call: { ...EVENT.call, extra: 1 } })).toThrow()
  })

  it('takes call.recording only as the literal ready, and does not require it', () => {
    const ready = { ...EVENT, call: { ...EVENT.call, state: 'ended', ended_at: '2026-11-25T09:01:00Z', recording: 'ready' } }
    expect(TelephonyEventSchema.parse(ready)).toEqual(ready)
    for (const other of ['available', 'READY', 'pending', null, true, 1]) {
      expect(() => TelephonyEventSchema.parse({ ...EVENT, call: { ...EVENT.call, recording: other } })).toThrow()
    }
    expect(TelephonyEventSchema.parse(EVENT)).toEqual(EVENT)
  })
})

describe('TelephonyLookupSchema', () => {
  it('parses a matched partner with the last calls', () => {
    const lookup = {
      number: '+966500000000',
      partner: { id: 4, name: 'Acme Trading', isCompany: true, company: null },
      calls: [CALL],
    }
    expect(TelephonyLookupSchema.parse(lookup)).toEqual(lookup)
  })

  it('parses an unknown number with no partner and no calls', () => {
    expect(TelephonyLookupSchema.parse({ number: '+966500000000', partner: null, calls: [] }).partner).toBeNull()
    expect(() => TelephonyLookupSchema.parse({ number: '0500000000', partner: null, calls: [] })).toThrow()
    expect(() => TelephonyLookupSchema.parse({ number: '+966500000000', partner: null, calls: [], extra: 1 })).toThrow()
  })
})

const SESSION = {
  wsUrl: 'wss://pbx.example.test/ws',
  extension: '1001',
  authUsername: '1001-a1b2c3d4',
  password: 'ephemeral-password-token',
  iceServers: [
    { urls: 'stun:stun.example.test:3478' },
    { urls: ['turn:turn.example.test:3478', 'turns:turn.example.test:5349'], username: '1700000300:1001', credential: 'abc123==' },
  ],
  expiresInSeconds: 120,
}

describe('TelephonySessionSchema', () => {
  it('accepts a valid WebRTC SIP session with STUN/TURN servers and ws/wss URLs', () => {
    expect(TelephonySessionSchema.parse(SESSION)).toEqual(SESSION)
    expect(TelephonySessionSchema.parse({ ...SESSION, wsUrl: 'ws://localhost:8088/ws', iceServers: [] }).iceServers).toEqual([])
    expect(TelephonySessionSchema.parse({ ...SESSION, expiresInSeconds: 1 }).expiresInSeconds).toBe(1)
  })

  it('rejects non-websocket URLs, invalid extensions, invalid auth usernames, and out-of-range expiry', () => {
    for (const wsUrl of ['https://pbx.example.test/ws', 'http://pbx.example.test/ws', 'wss://', 'ws://', '']) {
      expect(() => TelephonySessionSchema.parse({ ...SESSION, wsUrl })).toThrow()
    }
    for (const extension of ['1', '10-01', 'abc', '12345678901']) {
      expect(() => TelephonySessionSchema.parse({ ...SESSION, extension })).toThrow()
    }
    expect(() => TelephonySessionSchema.parse({ ...SESSION, authUsername: '' })).toThrow()
    expect(() => TelephonySessionSchema.parse({ ...SESSION, authUsername: 'a'.repeat(65) })).toThrow()
    expect(() => TelephonySessionSchema.parse({ ...SESSION, password: '' })).toThrow()
    for (const expiresInSeconds of [0, -1, 121, 60.5]) {
      expect(() => TelephonySessionSchema.parse({ ...SESSION, expiresInSeconds })).toThrow()
    }
    expect(() => TelephonySessionSchema.parse({ ...SESSION, extra: true })).toThrow()
  })

  it('validates TelephonyIceServerSchema strictly', () => {
    expect(TelephonyIceServerSchema.parse({ urls: 'stun:stun.example.test:3478' })).toEqual({
      urls: 'stun:stun.example.test:3478',
    })
    expect(() => TelephonyIceServerSchema.parse({ urls: '' })).toThrow()
    expect(() => TelephonyIceServerSchema.parse({ urls: [] })).toThrow()
    expect(() => TelephonyIceServerSchema.parse({ urls: [''] })).toThrow()
    expect(() => TelephonyIceServerSchema.parse({ urls: 'stun:x', username: '' })).toThrow()
    expect(() => TelephonyIceServerSchema.parse({ urls: 'stun:x', credential: '' })).toThrow()
    expect(() => TelephonyIceServerSchema.parse({ urls: 'stun:x', extra: 1 })).toThrow()
  })
})

describe('TelephonySessionRevokeSchema', () => {
  it('accepts boolean revoked and rejects extra keys or non-boolean values', () => {
    expect(TelephonySessionRevokeSchema.parse({ revoked: true })).toEqual({ revoked: true })
    expect(TelephonySessionRevokeSchema.parse({ revoked: false })).toEqual({ revoked: false })
    expect(() => TelephonySessionRevokeSchema.parse({ revoked: 'true' })).toThrow()
    expect(() => TelephonySessionRevokeSchema.parse({ revoked: true, extension: '1001' })).toThrow()
  })
})
