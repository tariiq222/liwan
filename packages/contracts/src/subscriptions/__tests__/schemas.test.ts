/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { z } from 'zod'
import {
  AdminLoginSchema,
  SubscriptionCycleChangeSchema,
  SubscriptionDeliveryWriteSchema,
  SubscriptionChargeSchema,
  SubscriptionCreateSchema,
  SubscriptionEditSchema,
  SUBSCRIPTION_LIMITS,
  WorkspaceSlugSchema,
  SubscriptionNoticeEventSchema,
  SubscriptionLineSchema,
  SubscriptionLineWriteSchema,
  SubscriptionListQuerySchema,
  SubscriptionLogRowSchema,
  SubscriptionReasonBodySchema,
  SubscriptionRefundSchema,
  SubscriptionSchema,
  SubscriptionPullQuerySchema,
  SubscriptionPullResponseSchema,
  SubscriptionSettleBodySchema,
  SubscriptionSettleRefusalDetailsSchema,
  SubscriptionSetLinesSchema,
  SubscriptionSnapshotSchema,
  SubscriptionSummarySchema,
  SubscriptionUsageWriteSchema,
  SubscriptionWriteAnswerSchema,
  SubscriptionsSettingsUpdateSchema,
} from '../index'

const FIXTURES = join(dirname(fileURLToPath(import.meta.url)), '../../../fixtures/events')
const fixture = (type: string) => JSON.parse(readFileSync(join(FIXTURES, `${type}.json`), 'utf8')).event.data

const TYPES = ['subscription.created', 'subscription.updated', 'subscription.ended']

describe('SubscriptionSnapshotSchema', () => {
  it.each(TYPES)('parses the %s fixture', (type) => {
    expect(SubscriptionSnapshotSchema.parse(fixture(type))).toEqual(fixture(type))
  })

  it('rejects a missing key, an extra key and a null where none is allowed', () => {
    const data = fixture('subscription.created')
    // The workspace address is the one key a snapshot may leave out.
    for (const key of Object.keys(data).filter(name => name !== 'workspace_slug')) {
      const { [key]: _removed, ...rest } = data
      expect(SubscriptionSnapshotSchema.safeParse(rest).success, key).toBe(false)
    }
    expect(SubscriptionSnapshotSchema.safeParse({ ...data, extra: 1 }).success).toBe(false)
    expect(SubscriptionSnapshotSchema.safeParse({ ...data, admin: { ...data.admin, role: 'x' } }).success).toBe(false)
    expect(SubscriptionSnapshotSchema.safeParse({ ...data, status: null }).success).toBe(false)
  })

  it('rejects a bad status, cycle, delivery state, date, timestamp, revision and portal URL', () => {
    const data = fixture('subscription.created')
    for (const patch of [
      { status: 'paused' }, { cycle: 'weekly' }, { delivery_state: 'sent' }, { founding_ends_on: '2027-3-1' },
      { renewal_date: '2027-02-30' }, { updated_at: '2026-12-21T09:00:00+03:00' }, { revision: 0 },
      { customer_portal_url: 'http://billing.example.com/my/statement/x' },
    ]) expect(SubscriptionSnapshotSchema.safeParse({ ...data, ...patch }).success, JSON.stringify(patch)).toBe(false)
  })

  it('rejects a line with quantity 0, a missing free_until and a bad country code', () => {
    const data = fixture('subscription.created')
    const line = data.lines[0]
    expect(SubscriptionSnapshotSchema.safeParse({ ...data, lines: [{ ...line, quantity: 0 }] }).success).toBe(false)
    expect(SubscriptionSnapshotSchema.safeParse({ ...data, lines: [{ product_code: 'APP-CRM', quantity: 1 }] }).success).toBe(false)
    const profile = { ...data.company_profile, address: { ...data.company_profile.address, country_code: 'SAU' } }
    expect(SubscriptionSnapshotSchema.safeParse({ ...data, company_profile: profile }).success).toBe(false)
  })

  it('accepts a null portal URL (no portal yet)', () => {
    const data = fixture('subscription.created')
    expect(SubscriptionSnapshotSchema.safeParse({ ...data, customer_portal_url: null }).success).toBe(true)
  })

  it('accepts a null address', () => {
    const data = fixture('subscription.created')
    expect(SubscriptionSnapshotSchema.safeParse({ ...data, company_profile: { ...data.company_profile, address: null } }).success).toBe(true)
  })
})

describe('write-back and pull', () => {
  const at = '2026-12-21T09:00:00Z'

  it('accepts a delivery write and refuses unknown keys, a long reason and a non-https workspace', () => {
    expect(SubscriptionDeliveryWriteSchema.safeParse({ state: 'delivered', workspace_url: 'https://w.example.com', reported_at: at }).success).toBe(true)
    expect(SubscriptionDeliveryWriteSchema.safeParse({ state: 'failed', reason: 'x'.repeat(501), reported_at: at }).success).toBe(false)
    expect(SubscriptionDeliveryWriteSchema.safeParse({ state: 'delivered', workspace_url: 'http://w.example.com', reported_at: at }).success).toBe(false)
    expect(SubscriptionDeliveryWriteSchema.safeParse({ state: 'delivered', reported_at: at, extra: 1 }).success).toBe(false)
    expect(SubscriptionDeliveryWriteSchema.safeParse({ state: 'delivered' }).success).toBe(false)
  })

  it('accepts a usage write and refuses a negative figure', () => {
    expect(SubscriptionUsageWriteSchema.safeParse({ lines: [{ product_code: 'APP-CRM', used: 3, limit: 5 }], reported_at: at }).success).toBe(true)
    expect(SubscriptionUsageWriteSchema.safeParse({ lines: [{ product_code: 'APP-CRM', used: -1 }], reported_at: at }).success).toBe(false)
  })

  it('answers applied true with a revision or applied false alone', () => {
    expect(SubscriptionWriteAnswerSchema.safeParse({ applied: true, revision: 2 }).success).toBe(true)
    expect(SubscriptionWriteAnswerSchema.safeParse({ applied: false }).success).toBe(true)
    expect(SubscriptionWriteAnswerSchema.safeParse({ applied: true }).success).toBe(false)
    expect(SubscriptionWriteAnswerSchema.safeParse({ applied: false, revision: 2 }).success).toBe(false)
  })

  it('parses the pull query with defaults and the response envelope', () => {
    expect(SubscriptionPullQuerySchema.parse({ updated_since: at })).toEqual({ updated_since: at, after_id: 0, limit: 100 })
    expect(SubscriptionPullQuerySchema.parse({ updated_since: at, after_id: '7', limit: '200' })).toEqual({ updated_since: at, after_id: 7, limit: 200 })
    expect(SubscriptionPullQuerySchema.safeParse({ updated_since: at, limit: 201 }).success).toBe(false)
    expect(SubscriptionPullQuerySchema.safeParse({ updated_since: at, limit: 0 }).success).toBe(false)
    const items = TYPES.map(fixture)
    expect(SubscriptionPullResponseSchema.parse({ items, total: 3 }).items).toHaveLength(3)
    expect(SubscriptionPullResponseSchema.safeParse({ items, total: 3, next: 1 }).success).toBe(false)
  })
})

describe('the workspace address', () => {
  it('is trimmed and lowercased, and keeps the host-label shape of 3 to 30 characters', () => {
    const { accepted, refused } = JSON.parse(readFileSync(join(FIXTURES, 'cases/workspace-slugs.json'), 'utf8')) as { accepted: { given: string; kept: string }[]; refused: string[] }
    for (const { given, kept } of accepted) expect(WorkspaceSlugSchema.parse(given)).toBe(kept)
    for (const bad of ['', ...refused]) expect(WorkspaceSlugSchema.safeParse(bad).success, bad).toBe(false)
  })

  it('is optional in the create and edit bodies, and an edit may clear it', () => {
    const create = { customer_id: 1, lines: [], admin_name: 'Sara', admin_login: 'sara@rowad.example.sa' }
    for (const extra of [{}, { workspace_slug: null }, { workspace_slug: 'rowad' }]) expect(SubscriptionCreateSchema.safeParse({ ...create, ...extra }).success).toBe(true)
    expect(SubscriptionCreateSchema.safeParse({ ...create, workspace_slug: 'a_b' }).success).toBe(false)
    expect(SubscriptionEditSchema.safeParse({ reason: 'fix', workspace_slug: null, expected_revision: 1 }).success).toBe(true)
    expect(SubscriptionEditSchema.safeParse({ reason: 'fix', workspace_slug: 'a_b', expected_revision: 1 }).success).toBe(false)
  })

  it('needs an email of at most 100 characters for a new administrator login', () => {
    const create = { customer_id: 1, lines: [], admin_name: 'Sara' }
    expect(SubscriptionCreateSchema.safeParse({ ...create, admin_login: ' Sara@Rowad.example.sa ' }).success).toBe(true)
    for (const admin_login of ['sara', `${'a'.repeat(60)}@${'b'.repeat(37)}.sa`]) expect(SubscriptionCreateSchema.safeParse({ ...create, admin_login }).success, admin_login).toBe(false)
  })

  it('states the login limit on the email itself, where the API document reads it', () => {
    expect(z.toJSONSchema(AdminLoginSchema)).toMatchObject({ format: 'email', maxLength: 100 })
  })

  it('is left out of a snapshot that chose none', () => {
    const data = fixture('subscription.created')
    const { workspace_slug: _none, ...without } = data
    expect(SubscriptionSnapshotSchema.safeParse(without).success).toBe(true)
    expect(SubscriptionSnapshotSchema.safeParse({ ...data, workspace_slug: 'rowad' }).success).toBe(true)
    expect(SubscriptionSnapshotSchema.safeParse({ ...data, workspace_slug: 3 }).success).toBe(false)
  })
})

describe('session bodies', () => {
  it('refuses an empty edit and an empty settings write', () => {
    expect(SubscriptionEditSchema.safeParse({ reason: 'fix' }).success).toBe(false)
    expect(SubscriptionEditSchema.safeParse({ reason: 'fix', external_ref: null }).success).toBe(true)
    expect(SubscriptionsSettingsUpdateSchema.safeParse({ revision: 1 }).success).toBe(false)
    expect(SubscriptionsSettingsUpdateSchema.safeParse({ revision: 1, grace_days: 91 }).success).toBe(false)
    expect(SubscriptionsSettingsUpdateSchema.safeParse({ revision: 1, grace_days: 7, default_cycle: 'yearly' }).success).toBe(true)
  })

  it('needs the cycle, its prices and a reason', () => {
    expect(SubscriptionCycleChangeSchema.safeParse({ reason: 'r', cycle: 'yearly', prices: [{ product_id: 1, unit_price: 10 }] }).success).toBe(true)
    expect(SubscriptionCycleChangeSchema.safeParse({ reason: 'r', cycle: 'yearly' }).success).toBe(false)
  })

  it('a manual settlement names the first and last day of the period, and no other reason body takes them', () => {
    const body = { reason: 'cheque', period_start: '2027-02-24', period_end: '2027-03-23' }
    expect(SubscriptionSettleBodySchema.parse(body)).toEqual(body)
    for (const key of ['reason', 'period_start', 'period_end'] as const) {
      const { [key]: _removed, ...rest } = body
      expect(SubscriptionSettleBodySchema.safeParse(rest).success, key).toBe(false)
    }
    for (const key of ['period_start', 'period_end']) {
      for (const value of [null, '', '2027-2-4', '2027-02-30', '2027-02-24T00:00:00Z', 20270224]) {
        expect(SubscriptionSettleBodySchema.safeParse({ ...body, [key]: value }).success, `${key} ${value}`).toBe(false)
      }
    }
    expect(SubscriptionSettleBodySchema.safeParse({ ...body, amount: 700 }).success).toBe(false)
    expect(SubscriptionReasonBodySchema.safeParse(body).success).toBe(false)
  })

  it('every refusal of a manual settlement names the requested period and the one it would cover', () => {
    const details = {
      reason: 'period_changed', requested_period_start: '2027-01-24', requested_period_end: '2027-02-23',
      period_start: '2027-02-24', period_end: '2027-03-23',
    }
    for (const reason of ['founding_not_ended', 'not_activatable', 'not_active', 'nothing_due', 'period_mismatch', 'period_changed']) {
      expect(SubscriptionSettleRefusalDetailsSchema.safeParse({ ...details, reason }).success, reason).toBe(true)
    }
    expect(SubscriptionSettleRefusalDetailsSchema.safeParse({ ...details, reason: 'ended' }).success).toBe(false)
    const none = { ...details, period_start: null, period_end: null }
    for (const reason of ['founding_not_ended', 'not_activatable', 'not_active', 'nothing_due', 'period_mismatch']) {
      expect(SubscriptionSettleRefusalDetailsSchema.parse({ ...none, reason })).toEqual({ ...none, reason })
      for (const key of ['period_start', 'period_end']) {
        expect(SubscriptionSettleRefusalDetailsSchema.safeParse({ ...details, reason, [key]: null }).success, `${reason} ${key}`).toBe(false)
      }
    }
    for (const nulls of [none, { ...details, period_start: null }, { ...details, period_end: null }]) {
      expect(SubscriptionSettleRefusalDetailsSchema.safeParse(nulls).success).toBe(false)
    }
    expect(SubscriptionSettleRefusalDetailsSchema.safeParse({ ...none, reason: 'nothing_due', extra: 1 }).success).toBe(false)
    expect(SubscriptionSettleRefusalDetailsSchema.safeParse({ ...details, requested_period_start: null }).success).toBe(false)
    expect(SubscriptionSettleRefusalDetailsSchema.safeParse({ ...details, extra: 1 }).success).toBe(false)
    for (const key of Object.keys(details)) {
      const { [key as keyof typeof details]: _removed, ...rest } = details
      expect(SubscriptionSettleRefusalDetailsSchema.safeParse(rest).success, key).toBe(false)
    }
  })
})

describe('the session record', () => {
  it('accepts a refund awaiting execution verification without granting permission', () => {
    const held = { allowed: false, reason: 'founding_execution_held' }
    expect(SubscriptionRefundSchema.parse(held)).toEqual(held)
    expect(SubscriptionRefundSchema.safeParse({ ...held, allowed: true }).success).toBe(false)
    expect(SubscriptionRefundSchema.safeParse({ ...held, disbursement: true }).success).toBe(false)
    expect(SubscriptionRefundSchema.safeParse({ ...held, reason: 'unknown_hold' }).success).toBe(false)
  })

  it('a charge carries no kind and the record carries the server\'s day', () => {
    expect(Object.keys(SubscriptionChargeSchema.shape)).not.toContain('kind')
    expect(Object.keys(SubscriptionSchema.shape)).toContain('today')
  })

  it('carries the usage of each line and the clocks of a failed delivery', () => {
    const line = { id: 1, product_id: 2, product_code: 'APP-CRM', product_name: 'CRM', quantity: 5, unit_price: 100, free_until: null, usage_used: 3, usage_limit: 5 }
    expect(SubscriptionLineSchema.safeParse(line).success).toBe(true)
    expect(SubscriptionLineSchema.safeParse({ ...line, usage_used: -1 }).success).toBe(false)
    for (const key of ['usage_reported_at', 'delivery_failed_at', 'refund_due_at'] as const) {
      const field = SubscriptionSchema.shape[key]
      expect(field.safeParse(null).success).toBe(true)
      expect(field.safeParse('2027-01-10T09:00:00Z').success).toBe(true)
      expect(field.safeParse('2027-01-10').success).toBe(false)
    }
  })

  it('carries the period a manual settlement acts on, in the detail alone', () => {
    const field = SubscriptionSchema.shape.settle_period
    expect(field.safeParse({ period_start: '2027-02-24', period_end: '2027-03-23' }).success).toBe(true)
    expect(field.safeParse(null).success).toBe(true)
    expect(field.safeParse(undefined).success).toBe(false)
    expect(field.safeParse({ period_start: '2027-02-24' }).success).toBe(false)
    expect(Object.keys(SubscriptionSummarySchema.shape)).not.toContain('settle_period')
  })

  it('names the twenty-one events a seller\'s bell can carry', () => {
    expect(SubscriptionNoticeEventSchema.options).toHaveLength(21)
  })

  it('parses a delivery log row', () => {
    const row = {
      id: 4, kind: 'delivery', from_status: 'pending', to_status: 'failed',
      old_date: null, new_date: null, detail: 'founding_failed', trigger: 'system',
      reason: null, user: null, at: '2026-12-21T09:00:00Z', charge_id: null, revision_after: 2,
    }
    expect(SubscriptionLogRowSchema.parse(row)).toEqual(row)
  })

  it('accepts seller_id in the list query and refuses a non-positive value', () => {
    expect(SubscriptionListQuerySchema.parse({ customer_id: 2, seller_id: 7 })).toEqual({ customer_id: 2, seller_id: 7 })
    for (const bad of [0, -1, 1.5]) {
      expect(SubscriptionListQuerySchema.safeParse({ customer_id: bad }).success, `customer_id ${bad}`).toBe(false)
      expect(SubscriptionListQuerySchema.safeParse({ seller_id: bad }).success, `seller_id ${bad}`).toBe(false)
    }
  })
})

describe('the modules of a line', () => {
  const snapshot = fixture('subscription.created')
  const served = { id: 1, product_id: 2, product_code: 'APP-HR', product_name: 'HR', quantity: 5, unit_price: 100, free_until: null, usage_used: 3, usage_limit: 5 }
  const write = { product_id: 2, quantity: 5 }
  const shapes = {
    snapshot: (line: object) => SubscriptionSnapshotSchema.safeParse({ ...snapshot, lines: [{ ...snapshot.lines[0], ...line }] }).success,
    served: (line: object) => SubscriptionLineSchema.safeParse({ ...served, ...line }).success,
    write: (line: object) => SubscriptionLineWriteSchema.safeParse({ ...write, ...line }).success,
  }
  const keys = (count: number) => Array.from({ length: count }, (_, index) => `hr.module_${index}`)

  it.each(Object.entries(shapes))('the %s line takes a list of feature keys and refuses a bad one', (_name, accepts) => {
    for (const options of [['hr.payroll', 'hr.attendance'], [], keys(SUBSCRIPTION_LIMITS.options), ['x'.repeat(SUBSCRIPTION_LIMITS.optionKey)]]) {
      expect(accepts({ options }), JSON.stringify(options)).toBe(true)
    }
    for (const options of [
      [''], [' hr.payroll'], ['hr.payroll '], ['x'.repeat(SUBSCRIPTION_LIMITS.optionKey + 1)], ['hr.payroll', 'hr.payroll'],
      keys(SUBSCRIPTION_LIMITS.options + 1), 'hr.payroll', {}, [1],
    ]) expect(accepts({ options }), JSON.stringify(options)).toBe(false)
  })

  it('is left out of a snapshot or served line without a choice, and never null there', () => {
    expect(SubscriptionSnapshotSchema.parse(snapshot)).toEqual(snapshot)
    expect(snapshot.lines[0]).not.toHaveProperty('options')
    expect(SubscriptionLineSchema.parse(served)).toEqual(served)
    expect(shapes.snapshot({ options: null })).toBe(false)
    expect(shapes.served({ options: null })).toBe(false)
  })

  it('may be left out of a write, and null there is no choice', () => {
    for (const line of [write, { ...write, options: null }, { ...write, options: [] }]) expect(SubscriptionLineWriteSchema.parse(line)).toEqual(line)
  })
})

describe('the limits of a line', () => {
  const snapshot = fixture('subscription.created')
  const served = { id: 1, product_id: 2, product_code: 'APP-INBOX', product_name: 'Inbox', quantity: 5, unit_price: 100, free_until: null, usage_used: 3, usage_limit: 5 }
  const write = { product_id: 2, quantity: 5 }
  const shapes = {
    snapshot: { schema: SubscriptionSnapshotSchema, body: (line: object) => ({ ...snapshot, lines: [{ ...snapshot.lines[0], ...line }] }) },
    served: { schema: SubscriptionLineSchema, body: (line: object) => ({ ...served, ...line }) },
    write: { schema: SubscriptionLineWriteSchema, body: (line: object) => ({ ...write, ...line }) },
  }
  const entries = (count: number) => Object.fromEntries(Array.from({ length: count }, (_, index) => [`inbox.limit_${index}`, index]))
  const longKey = `inbox.${'x'.repeat(SUBSCRIPTION_LIMITS.optionKey - 'inbox.'.length)}`

  it.each(Object.entries(shapes))('the %s line keeps a map of limit keys and may leave it out', (_name, { schema, body }) => {
    for (const line of [{ limits: { 'inbox.channels': 2 } }, { limits: {} }, {}]) expect(schema.parse(body(line))).toEqual(body(line))
  })

  it.each(Object.entries(shapes))('the %s line refuses a bad limits map', (_name, { schema, body }) => {
    const accepts = (limits: unknown) => schema.safeParse(body({ limits })).success
    for (const limits of [{ 'inbox.channels': 0 }, { 'inbox.channels': SUBSCRIPTION_LIMITS.limitValue }, entries(SUBSCRIPTION_LIMITS.limits), { [longKey]: 1 }]) {
      expect(accepts(limits), JSON.stringify(limits)).toBe(true)
    }
    for (const limits of [
      null, [], { 'inbox.channels': -1 }, { 'inbox.channels': 1.5 }, { 'inbox.channels': SUBSCRIPTION_LIMITS.limitValue + 1 },
      { 'inbox.channels': null }, { 'inbox.channels': '2' }, { ' inbox.channels': 1 }, { 'inbox.channels ': 1 }, { seats: 1 },
      { [`${longKey}x`]: 1 }, entries(SUBSCRIPTION_LIMITS.limits + 1),
    ]) expect(accepts(limits), JSON.stringify(limits)).toBe(false)
  })

  it('is not part of the reviewed line of a lines write', () => {
    const body = {
      expected_revision: 1, reason: 'change', lines: [write],
      expected_lines: [{ id: 1, product_id: 2, quantity: 5, unit_price: 100, free_until: null, options: null }],
    }
    expect(SubscriptionSetLinesSchema.safeParse(body).success).toBe(true)
    expect(SubscriptionSetLinesSchema.safeParse({ ...body, expected_lines: [{ ...body.expected_lines[0], limits: {} }] }).success).toBe(false)
  })
})
