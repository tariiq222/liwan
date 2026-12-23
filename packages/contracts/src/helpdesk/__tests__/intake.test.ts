import { describe, expect, it } from 'vitest'
import { z } from 'zod'
import {
  HelpdeskRequestAnswerSchema,
  HelpdeskRequestSchema,
  HelpdeskTicketPageSchema,
  HelpdeskTicketSchema,
  IntakeCreateSchema,
  IntakeListSchema,
  IntakeUpdateSchema,
  REQUEST_TYPE_CODES,
  RequestTypeCodeSchema,
  RequestTypeListSchema,
  RequestTypeSchema,
  RequestTypeUpdateSchema,
} from '..'

const request = {
  type: 'issue' as const,
  subject: 'The invoice page does not load',
  body: 'It spins forever.\nTried twice.',
  application: 'finance',
  page: '/finance/invoices/12',
  user: { name: 'Sara', email: 'sara@acme.test', login: 'sara' },
}

describe('the request a product sends', () => {
  it('accepts the whole body, and the body without its one optional field', () => {
    expect(HelpdeskRequestSchema.parse(request).type).toBe('issue')
    const { application: _application, ...minimal } = request
    expect(HelpdeskRequestSchema.safeParse(minimal).success).toBe(true)
  })

  it('requires the page the user was on', () => {
    const { page: _page, ...withoutPage } = request
    expect(HelpdeskRequestSchema.safeParse(withoutPage).success).toBe(false)
  })

  it('knows exactly the five request types', () => {
    expect(REQUEST_TYPE_CODES).toEqual(['feedback', 'issue', 'app_trial', 'subscription_change', 'subscription_cancel'])
    expect(RequestTypeCodeSchema.safeParse('complaint').success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, type: 'complaint' }).success).toBe(false)
  })

  it('names no customer and refuses an unknown field, at the top level and inside the user', () => {
    expect(HelpdeskRequestSchema.safeParse({ ...request, customer_id: 4 }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, user: { ...request.user, id: 3 } }).success).toBe(false)
  })

  it('bounds every text', () => {
    expect(HelpdeskRequestSchema.safeParse({ ...request, subject: '' }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, subject: '   ' }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, subject: 'x'.repeat(201) }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, subject: 'x'.repeat(200) }).success).toBe(true)
    expect(HelpdeskRequestSchema.safeParse({ ...request, body: 'x'.repeat(5001) }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, application: 'x'.repeat(65) }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, page: `/${'x'.repeat(2048)}` }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, user: { ...request.user, name: 'x'.repeat(201) } }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, user: { ...request.user, login: '' } }).success).toBe(false)
  })

  it('requires a page that starts with a slash', () => {
    expect(HelpdeskRequestSchema.safeParse({ ...request, page: 'finance/invoices' }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, page: 'https://acme.test/x' }).success).toBe(false)
  })

  it('requires an email with one at sign and no whitespace', () => {
    for (const email of ['sara', 'sara@', '@acme.test', 'a@b@c', 'sa ra@acme.test', `${'x'.repeat(250)}@a.test`]) {
      expect(HelpdeskRequestSchema.safeParse({ ...request, user: { ...request.user, email } }).success, email).toBe(false)
    }
  })

  it('refuses control characters, and lets only the body keep line breaks and tabs', () => {
    expect(HelpdeskRequestSchema.safeParse({ ...request, subject: 'a\nb' }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, subject: 'a\u0000b' }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, body: 'a\u0007b' }).success).toBe(false)
    expect(HelpdeskRequestSchema.safeParse({ ...request, body: 'a\tb\r\nc' }).success).toBe(true)
    expect(HelpdeskRequestSchema.safeParse({ ...request, user: { ...request.user, name: 'a\tb' } }).success).toBe(false)
  })
})

describe('the character rule, the same as the server', () => {
  const zwj = '\u{1F468}\u200D\u{1F469}\u200D\u{1F467}'
  const user = (patch: object) => ({ ...request.user, ...patch })

  it('lets joiners and directional marks through, in every text of the request', () => {
    for (const mark of ['\u200C', '\u200D', '\u200E', '\u200F', '\u061C']) {
      expect(HelpdeskRequestSchema.safeParse({ ...request, subject: `a${mark}b`, user: user({ name: `س${mark}ا`, login: `x${mark}y` }) }).success, mark).toBe(true)
    }
    expect(HelpdeskRequestSchema.safeParse({ ...request, subject: `Family ${zwj}`, body: zwj }).success).toBe(true)
  })

  it('refuses bidirectional embeddings, overrides and isolates and a lone surrogate in every text', () => {
    for (const bad of ['\u202A', '\u202B', '\u202C', '\u202D', '\u202E', '\u2066', '\u2067', '\u2068', '\u2069', '\uD800', '\uDC00']) {
      for (const patch of [
        { subject: `a${bad}b` }, { body: `a${bad}b` }, { application: `a${bad}b` }, { page: `/a${bad}b` },
        { user: user({ name: `a${bad}b` }) }, { user: user({ email: `a${bad}b@acme.test` }) }, { user: user({ login: `a${bad}b` }) },
      ]) {
        expect(HelpdeskRequestSchema.safeParse({ ...request, ...patch }).success, `${JSON.stringify(bad)} ${JSON.stringify(patch)}`).toBe(false)
      }
    }
  })

  it('counts code points, not UTF-16 units', () => {
    expect(HelpdeskRequestSchema.safeParse({ ...request, subject: '\u{1F600}'.repeat(200) }).success).toBe(true)
    expect(HelpdeskRequestSchema.safeParse({ ...request, subject: '\u{1F600}'.repeat(201) }).success).toBe(false)
    expect(RequestTypeUpdateSchema.safeParse({ next_step_en: '\u{1F600}'.repeat(500) }).success).toBe(true)
    expect(RequestTypeUpdateSchema.safeParse({ next_step_en: '\u{1F600}'.repeat(501) }).success).toBe(false)
    expect(IntakeCreateSchema.safeParse({ name: '\u{1F600}'.repeat(120) }).success).toBe(true)
    expect(IntakeCreateSchema.safeParse({ name: '\u{1F600}'.repeat(121) }).success).toBe(false)
  })

  it('applies to an intake name and a next step, and reads a stored astral next step back', () => {
    expect(IntakeCreateSchema.safeParse({ name: 'a\u202Eb' }).success).toBe(false)
    expect(IntakeCreateSchema.safeParse({ name: `a${zwj}` }).success).toBe(true)
    expect(RequestTypeUpdateSchema.safeParse({ next_step_ar: 'a\u202Ab' }).success).toBe(false)
    expect(RequestTypeUpdateSchema.safeParse({ next_step_ar: 'a\nb' }).success).toBe(true)
    const item = { code: 'issue', team: null, next_step_ar: '\u{1F600}'.repeat(500), next_step_en: 'ok' }
    expect(RequestTypeListSchema.safeParse({ items: [item], total: 1 }).success).toBe(true)
  })
})

describe('the answer to a product', () => {
  const answer = { ticket_number: 'HD00012', follow_up_url: 'https://acme.liwanos.com/helpdesk/portal/abc', next_step: 'We will contact you.' }

  it('carries the three things and nothing else', () => {
    expect(HelpdeskRequestAnswerSchema.parse(answer).ticket_number).toBe('HD00012')
    expect(HelpdeskRequestAnswerSchema.safeParse({ ...answer, id: 12 }).success).toBe(false)
  })

  it('needs an https follow-up link', () => {
    expect(HelpdeskRequestAnswerSchema.safeParse({ ...answer, follow_up_url: 'http://acme.test/x' }).success).toBe(false)
    expect(HelpdeskRequestAnswerSchema.safeParse({ ...answer, follow_up_url: '/helpdesk/portal/abc' }).success).toBe(false)
  })
})

describe('the request types a tenant words', () => {
  const item = { code: 'issue' as const, team: { id: 2, name: 'Support' }, next_step_ar: 'استلمنا بلاغك', next_step_en: 'We got your report' }

  it('reads the list and refuses an unknown code or field', () => {
    expect(RequestTypeListSchema.parse({ items: [item], total: 1 }).items[0].team?.name).toBe('Support')
    expect(RequestTypeListSchema.parse({ items: [{ ...item, team: null }], total: 1 }).items[0].team).toBeNull()
    expect(RequestTypeListSchema.safeParse({ items: [{ ...item, code: 'other' }], total: 1 }).success).toBe(false)
    expect(RequestTypeListSchema.safeParse({ items: [{ ...item, extra: 1 }], total: 1 }).success).toBe(false)
  })

  it('accepts any subset of a patch, with a null team that clears it', () => {
    expect(RequestTypeUpdateSchema.safeParse({}).success).toBe(true)
    expect(RequestTypeUpdateSchema.safeParse({ team_id: null }).success).toBe(true)
    expect(RequestTypeUpdateSchema.safeParse({ team_id: 0 }).success).toBe(false)
    expect(RequestTypeUpdateSchema.safeParse({ code: 'issue' }).success).toBe(false)
  })

  it('takes a null next step to go back to the default, and still refuses an empty one', () => {
    expect(RequestTypeUpdateSchema.safeParse({ next_step_ar: null, next_step_en: null }).success).toBe(true)
    expect(RequestTypeUpdateSchema.safeParse({ next_step_ar: '' }).success).toBe(false)
  })

  it('bounds the next step texts to 1..500 characters', () => {
    expect(RequestTypeUpdateSchema.safeParse({ next_step_ar: 'x'.repeat(500) }).success).toBe(true)
    expect(RequestTypeUpdateSchema.safeParse({ next_step_en: 'x'.repeat(501) }).success).toBe(false)
    expect(RequestTypeUpdateSchema.safeParse({ next_step_en: '  ' }).success).toBe(false)
  })
})

describe('the intakes', () => {
  const intake = { id: 5, name: 'Finance app', enabled: true, team: { id: 2, name: 'Support' }, category: null, priority: '2' as const }

  it('reads the list with its team, category and priority', () => {
    expect(IntakeListSchema.parse({ items: [intake], total: 1 }).items[0].priority).toBe('2')
    expect(IntakeListSchema.parse({ items: [{ ...intake, team: null, priority: null }], total: 1 }).items[0].team).toBeNull()
    expect(IntakeListSchema.safeParse({ items: [{ ...intake, priority: '9' }], total: 1 }).success).toBe(false)
    expect(IntakeListSchema.safeParse({ items: [{ ...intake, secret: 'x' }], total: 1 }).success).toBe(false)
  })

  it('requires a name of 1..120 characters to create one', () => {
    expect(IntakeCreateSchema.safeParse({ name: 'Finance app' }).success).toBe(true)
    expect(IntakeCreateSchema.safeParse({ name: '' }).success).toBe(false)
    expect(IntakeCreateSchema.safeParse({ name: 'x'.repeat(121) }).success).toBe(false)
    expect(IntakeCreateSchema.safeParse({ enabled: true }).success).toBe(false)
    expect(IntakeCreateSchema.safeParse({ name: 'A', id: 3 }).success).toBe(false)
  })

  it('takes a partial of the same fields to update one', () => {
    expect(IntakeUpdateSchema.safeParse({ enabled: false }).success).toBe(true)
    expect(IntakeUpdateSchema.safeParse({ team_id: null, category_id: null, priority: null }).success).toBe(true)
    expect(IntakeUpdateSchema.safeParse({ priority: 'high' }).success).toBe(false)
    expect(IntakeUpdateSchema.safeParse({ unknown: 1 }).success).toBe(false)
  })
})

describe('the ticket of a product request', () => {
  const row = {
    id: 1, number: 'HD00001', subject: 'S', team: null, stage: { id: 3, name: 'New', closed: false }, priority: 'medium' as const,
    assignee: null, requester: { kind: 'customer' as const, id: 4, name: 'Acme' }, category: null, type: null, request_type: 'issue' as const,
    channel: null, tags: [], sla: { state: 'none' as const, deadline: null, rows: [] },
    created_at: '2026-12-22T08:00:00Z', last_activity_at: '2026-12-22T08:00:00Z',
  }

  it('shows the request type on the row and refuses an unknown one', () => {
    expect(HelpdeskTicketPageSchema.parse({ items: [row], total: 1 }).items[0].request_type).toBe('issue')
    expect(HelpdeskTicketPageSchema.safeParse({ items: [{ ...row, request_type: 'complaint' }], total: 1 }).success).toBe(false)
  })

  it('shows who sent it, from where, on the ticket', () => {
    const ticket = {
      ...row, description: '<p>x</p>', related: [], first_response: { at: null, due: null }, assigned_at: null, closed_at: null,
      attachments: [], request_requester: { name: 'Sara', email: 'sara@acme.test', login: 'sara' },
      request_page: '/finance/invoices/12', request_application: 'finance', portal_link: null,
    }
    expect(HelpdeskTicketSchema.parse(ticket).request_requester?.login).toBe('sara')
    expect(HelpdeskTicketSchema.safeParse({ ...ticket, request_requester: { name: 'Sara' } }).success).toBe(false)
  })
})

describe('the JSON schema of the bounded texts (the OpenAPI document)', () => {
  const json = (schema: z.ZodType) => z.toJSONSchema(schema, { io: 'output', cycles: 'ref', reused: 'inline', unrepresentable: 'any' }) as {
    properties: Record<string, { minLength?: number; maxLength?: number; anyOf?: { minLength?: number; maxLength?: number }[]; properties?: Record<string, { minLength?: number; maxLength?: number }> }>
  }
  const bounds = (property?: { minLength?: number; maxLength?: number; anyOf?: { minLength?: number; maxLength?: number }[] }) => {
    const text = property?.anyOf ? property.anyOf.find(item => item.maxLength !== undefined) : property
    return [text?.minLength, text?.maxLength]
  }

  it('keeps minLength and maxLength of the request, the intake name and the next steps', () => {
    const request = json(HelpdeskRequestSchema)
    expect(bounds(request.properties.subject)).toEqual([1, 200])
    expect(bounds(request.properties.body)).toEqual([1, 5000])
    expect(bounds(request.properties.application)).toEqual([1, 64])
    expect(bounds(request.properties.page)).toEqual([1, 2048])
    expect(bounds(request.properties.user!.properties!.email)).toEqual([1, 254])
    expect(bounds(json(IntakeCreateSchema).properties.name)).toEqual([1, 120])
    expect(bounds(json(RequestTypeUpdateSchema).properties.next_step_ar)).toEqual([1, 500])
    expect(bounds(json(RequestTypeSchema).properties.next_step_en)).toEqual([1, 500])
  })
})
