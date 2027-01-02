import { describe, expect, it } from 'vitest'
import {
  InboxAgentShiftSourceSchema,
  InboxShiftOwnershipSchema,
  InboxShiftRequestCreateSchema,
  InboxShiftRequestDecidedBellRowSchema,
  InboxShiftRequestSchema,
} from '../index'

const REQUEST = {
  id: 12,
  date_start: '2027-01-03',
  date_end: null,
  note: 'صباحي فقط',
  state: 'pending',
  rejection_reason: null,
  can_withdraw: true,
  created_at: '2027-01-01T09:00:00Z',
}

const ROW = {
  id: 31,
  kind: 'inbox.shift_request_decided',
  request_id: 12,
  user_id: 7,
  title: 'Noura',
  outcome: 'applied',
  reason: null,
  created_at: '2027-01-01T09:00:00Z',
  is_read: false,
}

describe('inbox shift request', () => {
  it('a withdrawn request with can_withdraw false parses', () => {
    const withdrawn = { ...REQUEST, state: 'withdrawn', can_withdraw: false }
    expect(InboxShiftRequestSchema.parse(withdrawn)).toEqual(withdrawn)
  })

  it('a request without can_withdraw, with an unknown state or an extra key is rejected', () => {
    expect(InboxShiftRequestSchema.safeParse({ ...REQUEST, can_withdraw: undefined }).success).toBe(false)
    expect(InboxShiftRequestSchema.safeParse({ ...REQUEST, state: 'cancelled' }).success).toBe(false)
    expect(InboxShiftRequestSchema.safeParse({ ...REQUEST, employee_id: 10 }).success).toBe(false)
  })
})

describe('inbox agent shift source', () => {
  it('a source managed by inbox has an empty week and a null request', () => {
    const inbox = { managed_by: 'inbox', week: [], request: null, can_request: false }
    expect(InboxAgentShiftSourceSchema.parse(inbox)).toEqual(inbox)
    // The caller's own request stays once HR no longer owns the person.
    expect(InboxAgentShiftSourceSchema.parse({ ...inbox, request: REQUEST }).request).toEqual(REQUEST)
  })

  it('a source managed by hr carries days, times and the request', () => {
    const hr = { managed_by: 'hr', week: [{ date: '2027-01-03', shifts: [{ from: '09:00', to: '17:00' }] }], request: REQUEST, can_request: true }
    expect(InboxAgentShiftSourceSchema.parse(hr)).toEqual(hr)
    expect(InboxAgentShiftSourceSchema.safeParse({ ...hr, week: [{ ...hr.week[0], schedule: null }] }).success).toBe(false)
    expect(InboxAgentShiftSourceSchema.safeParse({ ...hr, can_request: undefined }).success).toBe(false)
  })

  it('counts the agents HR owns', () => {
    expect(InboxShiftOwnershipSchema.parse({ agents: 2, managed_by_hr: 1 })).toEqual({ agents: 2, managed_by_hr: 1 })
    expect(InboxShiftOwnershipSchema.safeParse({ agents: 2 }).success).toBe(false)
  })
})

describe('inbox shift request create body', () => {
  it('a create body rejects an empty note and a note over 1000 characters', () => {
    const body = { date_start: '2027-01-03', note: 'صباحي فقط' }
    expect(InboxShiftRequestCreateSchema.parse(body)).toEqual(body)
    for (const note of ['', '   ', 'x'.repeat(1001)]) expect(InboxShiftRequestCreateSchema.safeParse({ ...body, note }).success).toBe(false)
  })
})

describe('inbox shift request outcome bell row', () => {
  it('an outcome row parses with a null user and rejects an outcome of pending', () => {
    expect(InboxShiftRequestDecidedBellRowSchema.parse({ ...ROW, user_id: null }).user_id).toBeNull()
    expect(InboxShiftRequestDecidedBellRowSchema.safeParse({ ...ROW, outcome: 'pending' }).success).toBe(false)
  })
})
