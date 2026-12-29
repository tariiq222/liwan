import { describe, expect, it } from 'vitest'
import type { z } from 'zod'
import * as queue from '../index'
import {
  QueueBoardSchema,
  QueueBusEventSchema,
  QueueDestinationSchema,
  QueueDeviceListSchema,
  QueueDevicePairRequestSchema,
  QueueDevicePatchSchema,
  QueueDeviceSchema,
  QueueDisplayAnswerSchema,
  QueueDisplayBoardSchema,
  QueueDisplayCallSchema,
  QueueEntryConfigSchema,
  QueueEntryIssueRequestSchema,
  QueueHoursCreateSchema,
  QueueHoursListSchema,
  QueueHoursPatchSchema,
  QueueHoursSchema,
  QueueIssueRequestSchema,
  QueueIssuedSchema,
  QueueKioskAnswerSchema,
  QueueKioskConfigSchema,
  QueueKioskIssueRequestSchema,
  QueueNextRequestSchema,
  QueuePairingSchema,
  QueuePairingStatusSchema,
  QueuePointCreateSchema,
  QueuePointListSchema,
  QueuePointPatchSchema,
  QueuePointSchema,
  QueuePriorityCreateSchema,
  QueuePriorityListSchema,
  QueuePriorityPatchSchema,
  QueuePrioritySchema,
  QueuePublicIssuedSchema,
  QueuePublicServiceSchema,
  QueuePublicTicketSchema,
  QueueReportRowSchema,
  QueueReportSchema,
  QueueServiceCreateSchema,
  QueueServiceListSchema,
  QueueServicePatchSchema,
  QueueServiceRefSchema,
  QueueServiceSchema,
  QueueSettingsPatchSchema,
  QueueSettingsSchema,
  QueueSlipSchema,
  QueueStepSchema,
  QueueTicketAccessSchema,
  QueueTicketListSchema,
  QueueTicketSchema,
  QueueTransferRequestSchema,
  QueueUserRefSchema,
} from '../index'

const AT = '2026-12-28T09:30:00Z'
const DAY = '2026-12-28'
const KEY = 'abcdefgh_ABC-1234'

const userRef = { id: 7, name: 'Sara' }
const serviceRef = { id: 1, name_ar: 'الاستشارات', name_en: 'Consultations', public_label: 'استشارات', prefix: 'A' }
const destination = { ar: 'عيادة 3', en: 'Clinic 3' }
const service = {
  ...serviceRef, sequence: 10, active: true, point_word: 'inherit', point_word_custom_ar: null,
  point_word_custom_en: null, call_order: 'promised_time', booked_ratio: 2, window_before_minutes: 15,
  window_after_minutes: 15, no_show_action: 'close', long_wait_minutes: 0,
}
const point = { id: 2, label: '3', queue_ids: [1], active: true, operator: userRef, opened_at: AT }
const priority = { id: 3, name_ar: 'كبار السن', name_en: 'Elderly', weight: 10, kiosk_selectable: true, active: true }
const hours = { id: 4, queue_id: null, weekday: 0, from_minute: 480, to_minute: 960 }
const settings = {
  revision: 0, timezone: 'Asia/Riyadh', default_point_word: 'window', point_word_custom_ar: null,
  point_word_custom_en: null, recall_limit: 3, transfer_position: 'keep_time', closing_policy: 'serve_remaining',
  numbering_reset: 'daily', numbering_reset_from: null, display_identity: 'number', show_estimated_wait: false,
  kiosk_walk_in: 'allowed', mobile_issuing: false, announcement_language: 'ar', ticket_heading_ar: null,
  ticket_heading_en: null, ticket_footer_ar: null, ticket_footer_en: null, ticket_paper: '80mm',
  ticket_output: 'print', mobile_entry: null,
}
const step = {
  id: 11, queue: serviceRef, state: 'called', outcome: null, entered_at: AT, queued_at: AT, sent_back: false,
  called_at: AT, call_count: 1, called_by: userRef, point: { id: 2, label: '3' }, destination,
  started_at: null, left_at: null, auto_closed: false, service_owned: false,
}
const ticket = {
  id: 21, number: 'A-027', day: DAY, state: 'open', priority_class: 'walk_in', priority: null,
  display_label: null, source: 'reception', links: [], promised_at: null, created_at: AT, steps: [step],
  actions: ['recall', 'start'],
}
const slip = {
  number: 'A-027', branch_name: 'Main', queue_public_label: 'استشارات', issued_at: AT, heading_ar: 'ليوان',
  heading_en: 'Liwan', footer_ar: null, footer_en: null, paper: '80mm', output: 'print', waiting_ahead: 4,
  estimated_wait_minutes: null,
}
const access = { ticket_id: 21, token: 'secret' }
const issued = { ticket, access, slip }
const publicIssued = { access, slip }
const reportRow = {
  id: 1, name_ar: 'الاستشارات', name_en: 'Consultations', issued: 10, called: 9, served: 8, no_show: 1, cancelled: 0, transferred: 0,
  avg_wait_seconds: 120, avg_service_seconds: null,
}
const report = { from: DAY, to: DAY, by_queue: [reportRow], by_point: [{ ...reportRow, name_en: null, issued: null }], by_agent: [] }
const board = {
  day: DAY, server_time: AT, cursor: 'c1', my_point_id: null,
  queues: [{ queue: serviceRef, call_order: 'arrival', issuing_open: true, waiting: 1, longest_wait_seconds: null, next: [ticket] }],
  points: [{ id: 2, label: '3', queue_ids: [1], operator: null, opened_at: null, current: ticket }],
}
const device = {
  id: 5, name: 'Lobby', kind: 'display', queue_ids: [1], paired_at: AT, last_seen_at: null, voice_available: null,
}
const pairing = { device_id: 5, code: 'ABC234', secret: 's', expires_at: AT }
const pairingStatus = { state: 'pending', kind: null, token: null }
const displayCall = {
  step_id: 11, call_count: 1, number: 'A-027', label: null, queue_public_label: 'استشارات', destination, called_at: AT,
}
const displayBoard = { branch_name: 'Main', announcement_language: 'both', calls: [displayCall] }
const displayAnswer = { cursor: 'c1', board: displayBoard }
const publicService = { id: 1, public_label: 'استشارات', issuing_open: true, waiting: 2, estimated_wait_minutes: null }
const kioskConfig = {
  branch_name: 'Main', walk_in: true, check_in: false, queues: [publicService],
  priorities: [{ id: 3, name_ar: 'كبار السن', name_en: 'Elderly' }],
}
const kioskAnswer = { cursor: 'c1', config: kioskConfig }
const entryConfig = { branch_name: 'Main', queues: [publicService] }
const publicTicket = {
  number: 'A-027', branch_name: 'Main', queue_public_label: 'استشارات', state: 'waiting', label: null,
  destination: null, waiting_ahead: 2, estimated_wait_minutes: 10, can_cancel: true,
}
const list = (item: unknown) => ({ items: [item], total: 1 })

const responses: [string, z.ZodType, Record<string, unknown>][] = [
  ['QueueUserRef', QueueUserRefSchema, userRef],
  ['QueueServiceRef', QueueServiceRefSchema, serviceRef],
  ['QueueDestination', QueueDestinationSchema, destination],
  ['QueueService', QueueServiceSchema, service],
  ['QueueServiceList', QueueServiceListSchema, list(service)],
  ['QueuePoint', QueuePointSchema, point],
  ['QueuePointList', QueuePointListSchema, list(point)],
  ['QueuePriority', QueuePrioritySchema, priority],
  ['QueuePriorityList', QueuePriorityListSchema, list(priority)],
  ['QueueHours', QueueHoursSchema, hours],
  ['QueueHoursList', QueueHoursListSchema, list(hours)],
  ['QueueSettings', QueueSettingsSchema, settings],
  ['QueueStep', QueueStepSchema, step],
  ['QueueTicket', QueueTicketSchema, ticket],
  ['QueueTicketList', QueueTicketListSchema, list(ticket)],
  ['QueueSlip', QueueSlipSchema, slip],
  ['QueueTicketAccess', QueueTicketAccessSchema, access],
  ['QueueIssued', QueueIssuedSchema, issued],
  ['QueuePublicIssued', QueuePublicIssuedSchema, publicIssued],
  ['QueueBoard', QueueBoardSchema, board],
  ['QueueReport', QueueReportSchema, report],
  ['QueueReportRow', QueueReportRowSchema, reportRow],
  ['QueueDevice', QueueDeviceSchema, device],
  ['QueueDeviceList', QueueDeviceListSchema, list(device)],
  ['QueuePairing', QueuePairingSchema, pairing],
  ['QueuePairingStatus', QueuePairingStatusSchema, pairingStatus],
  ['QueueDisplayCall', QueueDisplayCallSchema, displayCall],
  ['QueueDisplayBoard', QueueDisplayBoardSchema, displayBoard],
  ['QueueDisplayAnswer', QueueDisplayAnswerSchema, displayAnswer],
  ['QueuePublicService', QueuePublicServiceSchema, publicService],
  ['QueueKioskConfig', QueueKioskConfigSchema, kioskConfig],
  ['QueueKioskAnswer', QueueKioskAnswerSchema, kioskAnswer],
  ['QueueEntryConfig', QueueEntryConfigSchema, entryConfig],
  ['QueuePublicTicket', QueuePublicTicketSchema, publicTicket],
  ['QueueBusEvent', QueueBusEventSchema, { company_id: 1, queue_ids: [1] }],
]

describe('queue response schemas', () => {
  it.each(responses)('%s parses its exact keys and refuses another', (_name, schema, sample) => {
    expect(schema.parse(sample)).toEqual(sample)
    expect(schema.safeParse({ ...sample, company_secret: 1 }).success).toBe(false)
  })

  it('lets a ticket link carry a bridge\'s own keys', () => {
    expect(QueueTicketSchema.parse({ ...ticket, links: [{ kind: 'appointments.booking', booking_id: 4 }] }).links).toEqual([
      { kind: 'appointments.booking', booking_id: 4 },
    ])
  })

  it('answers an unchanged cursor with no body', () => {
    expect(QueueDisplayAnswerSchema.parse({ cursor: 'c1', board: null }).board).toBeNull()
    expect(QueueKioskAnswerSchema.parse({ cursor: 'c1', config: null }).config).toBeNull()
  })

  it('caps the board\'s next tickets and the display\'s calls', () => {
    const queues = [{ ...board.queues[0], next: Array(6).fill(ticket) }]
    expect(QueueBoardSchema.safeParse({ ...board, queues }).success).toBe(false)
    expect(QueueDisplayBoardSchema.safeParse({ ...displayBoard, calls: Array(11).fill(displayCall) }).success).toBe(false)
  })
})

describe('queue request schemas', () => {
  it('creates a service from its names and prefix and patches any subset', () => {
    const create = { name_ar: 'الاستشارات', name_en: 'Consultations', public_label: 'استشارات', prefix: 'AB' }
    expect(QueueServiceCreateSchema.parse(create)).toEqual(create)
    expect(QueueServiceCreateSchema.safeParse({ ...create, prefix: 'a1' }).success).toBe(false)
    expect(QueueServiceCreateSchema.safeParse({ ...create, id: 1 }).success).toBe(false)
    expect(QueueServicePatchSchema.parse({ active: false })).toEqual({ active: false })
    expect(QueueServicePatchSchema.safeParse({ booked_ratio: 11 }).success).toBe(false)
    expect(QueueServicePatchSchema.safeParse({ window_before_minutes: 121 }).success).toBe(false)
  })

  it('creates and patches points, priorities and hours', () => {
    expect(QueuePointCreateSchema.parse({ label: '3', queue_ids: [1] })).toEqual({ label: '3', queue_ids: [1] })
    expect(QueuePointCreateSchema.safeParse({ label: '3', queue_ids: [1], operator: null }).success).toBe(false)
    expect(QueuePointCreateSchema.parse({ label: '3' })).toEqual({ label: '3' })
    expect(QueuePointPatchSchema.safeParse({ opened_at: AT }).success).toBe(false)
    const create = { name_ar: 'كبار السن', name_en: 'Elderly', weight: 10 }
    expect(QueuePriorityCreateSchema.parse(create)).toEqual(create)
    expect(QueuePriorityCreateSchema.parse({ name_ar: 'كبار السن', name_en: 'Elderly' })).not.toHaveProperty('weight')
    expect(QueuePriorityPatchSchema.safeParse({ weight: 101 }).success).toBe(false)
    expect(QueueHoursCreateSchema.parse({ weekday: 6, from_minute: 0, to_minute: 1440 }).weekday).toBe(6)
    expect(QueueHoursPatchSchema.safeParse({ weekday: 7 }).success).toBe(false)
    expect(QueueHoursPatchSchema.safeParse({ to_minute: 0 }).success).toBe(false)
  })

  it('bounds the numeric settings', () => {
    expect(QueueSettingsPatchSchema.safeParse({ revision: 1, recall_limit: 6 }).success).toBe(false)
    expect(QueueSettingsPatchSchema.parse({ revision: 1, recall_limit: 5 }).recall_limit).toBe(5)
  })

  it('requires a revision and cannot send the computed settings', () => {
    expect(QueueSettingsPatchSchema.safeParse({ recall_limit: 2 }).success).toBe(false)
    expect(QueueSettingsPatchSchema.safeParse({ revision: 1, numbering_reset_from: DAY }).success).toBe(false)
    expect(QueueSettingsPatchSchema.safeParse({ revision: 1, mobile_entry: null }).success).toBe(false)
  })

  it('requires a well-formed request key on the public issuing requests only', () => {
    expect(QueueKioskIssueRequestSchema.safeParse({ token: 't', queue_id: 1 }).success).toBe(false)
    expect(QueueKioskIssueRequestSchema.safeParse({ token: 't', queue_id: 1, request_key: 'short' }).success).toBe(false)
    expect(QueueKioskIssueRequestSchema.safeParse({ token: 't', queue_id: 1, request_key: KEY }).success).toBe(true)
    expect(QueueEntryIssueRequestSchema.safeParse({ branch_id: 1, token: 't', queue_id: 1 }).success).toBe(false)
    expect(QueueEntryIssueRequestSchema.safeParse({ branch_id: 1, token: 't', queue_id: 1, request_key: KEY }).success).toBe(true)
    expect(QueueIssueRequestSchema.safeParse({ queue_id: 1 }).success).toBe(true)
    expect(QueueIssueRequestSchema.safeParse({ queue_id: 1, request_key: `${KEY}!` }).success).toBe(false)
  })

  it('checks the action and device requests', () => {
    expect(QueueTransferRequestSchema.parse({ queue_id: 2 })).toEqual({ queue_id: 2 })
    expect(QueueNextRequestSchema.parse({})).toEqual({})
    expect(QueueNextRequestSchema.safeParse({ pick: 'special' }).success).toBe(false)
    const pair = { code: 'abc 234', kind: 'kiosk', name: 'Door', queue_ids: [1] }
    expect(QueueDevicePairRequestSchema.parse(pair)).toEqual(pair)
    expect(QueueDevicePatchSchema.parse({ name: 'Door' })).toEqual({ name: 'Door' })
    expect(QueueDevicePatchSchema.safeParse({ kind: 'display' }).success).toBe(false)
  })
})

describe('queue barrel', () => {
  it('exports nothing outside the Queue prefix', () => {
    expect(Object.keys(queue).filter(name => !name.startsWith('Queue'))).toEqual([])
  })
})
