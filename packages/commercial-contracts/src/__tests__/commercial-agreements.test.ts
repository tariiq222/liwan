import { describe, expect, it } from 'vitest'
import {
  AGREEMENT_REFUSALS, AGREEMENT_REFUSAL_CODES, GUIDE_INCLUDED_DEFAULTS, AUDIT_ACTIONS, PROCESS_STEPS, VENDOR_ROLES, agreementApproveRequestSchema, agreementDraftSchema, agreementEditSchema,
  agreementDiscardRequestSchema, agreementIssueAnswerSchema, agreementIssueRequestSchema, agreementReturnRequestSchema, agreementListSchema, agreementRefusalCodeSchema, agreementSchema, agreementTermsSchema, customerAgreementAnswerSchema,
  customerAgreementSchema, customerCreateSchema, guidePriceListSchema, guidePricePutSchema, guidePriceSchema, processChangesSchema, subscriptionRevisionSchema, vendorCapabilitySchema,
  type Agreement, type AgreementTerms,
} from '../index.js'
import { AGREEMENT_FLOWS, CUSTOMER_AGREEMENT_FLOWS } from '../testing.js'

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const at = '2031-01-01T10:00:00.000Z'
const terms: AgreementTerms = {
  catalog_release_id: id(1), apps: ['projects', 'crm'], users: 3, storage_mb: 10240, extra_branches: 0, ai_allowance_units: null, trial_days: 0,
  cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 50000, setup_fee_minor: 100000, currency: 'SAR', exponent: 2, starts: 'now',
}
const agreement: Agreement = {
  id: id(2), customer_id: id(3), version: 1, origin: 'deal', status: 'draft', edit_revision: 1, seller: { id: 7, display_name: 'Sara' }, terms, digest: 'a'.repeat(64),
  issued_at: null, guide_minor: 90000, floor_minor: 60000, needs_approval: false, approval: null, withdrawable: false, flow: AGREEMENT_FLOWS.draft, created_at: at,
}
const accepts = (change: Record<string, unknown>) => agreementTermsSchema.safeParse({ ...terms, ...change }).success

describe('agreementTermsSchema', () => {
  it('accepts a deal with a term and one with an end date', () => {
    expect(agreementTermsSchema.parse(terms)).toEqual(terms)
    expect(accepts({ term_months: null, end_date: '2032-01-01' })).toBe(true)
  })
  it('needs exactly one of term_months and end_date', () => {
    expect(accepts({ term_months: null, end_date: null })).toBe(false)
    expect(accepts({ term_months: 12, end_date: '2032-01-01' })).toBe(false)
    expect(accepts({ term_months: 0 })).toBe(false)
    expect(accepts({ term_months: 121 })).toBe(false)
    expect(accepts({ term_months: 120 })).toBe(true)
  })
  it('holds 1 to 64 applications, each once', () => {
    expect(accepts({ apps: [] })).toBe(false)
    expect(accepts({ apps: ['crm', 'crm'] })).toBe(false)
    expect(accepts({ apps: Array.from({ length: 64 }, (_, i) => `app_${i}`) })).toBe(true)
    expect(accepts({ apps: Array.from({ length: 65 }, (_, i) => `app_${i}`) })).toBe(false)
    expect(accepts({ apps: ['CRM'] })).toBe(false)
  })
  it('keeps storage in whole gigabytes', () => {
    expect(accepts({ storage_mb: 1024 })).toBe(true)
    expect(accepts({ storage_mb: 1500 })).toBe(false)
    expect(accepts({ storage_mb: 0 })).toBe(false)
    expect(accepts({ storage_mb: 10240.5 })).toBe(false)
  })
  it('admits the required administrator and sets no cap on users', () => {
    expect(accepts({ users: 0 })).toBe(false)
    expect(accepts({ users: null })).toBe(false)
    expect(accepts({ users: 1 })).toBe(true)
    expect(accepts({ users: 5000 })).toBe(true)
  })
  it('bounds branches, trial days, the AI allowance and the amounts, in whole numbers', () => {
    expect(accepts({ extra_branches: 1000 })).toBe(true)
    expect(accepts({ extra_branches: 1001 })).toBe(false)
    expect(accepts({ trial_days: 90 })).toBe(true)
    expect(accepts({ trial_days: 91 })).toBe(false)
    expect(accepts({ ai_allowance_units: 0 })).toBe(true)
    expect(accepts({ ai_allowance_units: -1 })).toBe(false)
    for (const field of ['recurring_minor', 'setup_fee_minor'] as const) {
      expect(accepts({ [field]: 0 })).toBe(true)
      expect(accepts({ [field]: -1 })).toBe(false)
      expect(accepts({ [field]: 10.5 })).toBe(false)
    }
  })
  it('refuses an unknown field, a bad currency and a bad start', () => {
    expect(accepts({ plan_id: id(9) })).toBe(false)
    expect(accepts({ currency: 'sar' })).toBe(false)
    expect(accepts({ exponent: 5 })).toBe(false)
    expect(accepts({ starts: 'later' })).toBe(false)
  })
})

describe('agreement bodies', () => {
  it('takes the customer and the terms of a draft, and the revision of an edit', () => {
    expect(agreementDraftSchema.safeParse({ customer_id: id(3), terms }).success).toBe(true)
    expect(agreementDraftSchema.safeParse({ customer_id: id(3), terms, status: 'issued' }).success).toBe(false)
    expect(agreementEditSchema.safeParse({ edit_revision: 2, terms }).success).toBe(true)
    expect(agreementEditSchema.safeParse({ terms }).success).toBe(false)
  })
  it('needs a key to issue and the digest seen to approve', () => {
    expect(agreementIssueRequestSchema.safeParse({ edit_revision: 1, idempotency_key: id(5) }).success).toBe(true)
    expect(agreementIssueRequestSchema.safeParse({ edit_revision: 1, idempotency_key: 'k' }).success).toBe(false)
    expect(agreementApproveRequestSchema.safeParse({ edit_revision: 1, digest: 'a'.repeat(64), reason: 'Strategic customer' }).success).toBe(true)
    expect(agreementApproveRequestSchema.safeParse({ edit_revision: 1, reason: 'Strategic customer' }).success).toBe(false)
  })
  it('answers an issue with an order, or with none when the agreement starts at renewal', () => {
    expect(agreementIssueAnswerSchema.safeParse({ agreement, order: null, replay: false }).success).toBe(true)
    expect(agreementIssueAnswerSchema.safeParse({ agreement, replay: false }).success).toBe(false)
  })
})

describe('agreementSchema', () => {
  it('accepts a deal with a seller and a conversion without one, and no other pairing', () => {
    expect(agreementSchema.safeParse(agreement).success).toBe(true)
    expect(agreementSchema.safeParse({ ...agreement, origin: 'conversion', seller: null }).success).toBe(true)
    expect(agreementSchema.safeParse({ ...agreement, seller: null }).success).toBe(false)
    expect(agreementSchema.safeParse({ ...agreement, origin: 'conversion' }).success).toBe(false)
  })
  it('reads a conversion as it was sold, and holds a deal and every write to the rules of a new one', () => {
    const sold = { ...terms, apps: [], storage_mb: 1500, extra_branches: 4000 }, converted = { ...agreement, origin: 'conversion', seller: null, status: 'active', issued_at: at, terms: sold }
    expect(agreementSchema.safeParse(converted).success).toBe(true)
    expect(agreementSchema.safeParse({ ...converted, terms: { ...sold, storage_mb: -1 } }).success).toBe(false)
    expect(agreementSchema.safeParse({ ...converted, terms: { ...sold, end_date: '2032-01-01' } }).success).toBe(false)
    for (const over of [{ apps: [] }, { storage_mb: 1500 }, { extra_branches: 4000 }]) {
      expect(agreementSchema.safeParse({ ...agreement, terms: { ...terms, ...over } }).success, JSON.stringify(over)).toBe(false)
      expect(agreementDraftSchema.safeParse({ customer_id: id(3), terms: { ...terms, ...over } }).success).toBe(false)
      expect(agreementEditSchema.safeParse({ edit_revision: 1, terms: { ...terms, ...over } }).success).toBe(false)
    }
    const { catalog_release_id: _release, ...shown } = sold
    expect(customerAgreementSchema.safeParse({ id: id(2), version: 1, status: 'active', issued_at: at, flow: CUSTOMER_AGREEMENT_FLOWS.active, ...shown }).success).toBe(true)
  })
  it('lists in the {items,total} envelope only', () => {
    expect(agreementListSchema.safeParse({ items: [agreement], total: 1 }).success).toBe(true)
    expect(agreementListSchema.safeParse({ items: [agreement], total: 1, page: 1 }).success).toBe(false)
  })
  it('always says where the deal stands, and a limit or a return only with its own reason', () => {
    const { flow: _flow, ...silent } = agreement, flow = (over: object) => agreementSchema.safeParse({ ...agreement, flow: { ...AGREEMENT_FLOWS.draft, ...over } }).success
    expect(agreementSchema.safeParse(silent).success).toBe(false)
    const { returned } = AGREEMENT_FLOWS.draft_returned, { limit } = AGREEMENT_FLOWS.scheduled_above_usage
    expect(flow({ reason: 'returned', returned })).toBe(true)
    expect(flow({ reason: 'returned' })).toBe(false)
    expect(flow({ returned })).toBe(false)
    expect(flow({ reason: 'above_usage', limit })).toBe(true)
    expect(flow({ reason: 'above_usage' })).toBe(false)
    expect(flow({ reason: 'deferred' })).toBe(true)
    expect(flow({ limit })).toBe(false)
    expect(flow({ amount: undefined })).toBe(false)
    const amount = { currency: 'SAR', exponent: 2, minor: 4000 }
    expect(flow({ amount, order_id: 'o1', invoice_id: 'i1' })).toBe(true); expect(flow({ amount, order_id: 'o1' })).toBe(true)
    // The amount and the order it belongs to come together; an invoice never without its order.
    for (const over of [{ amount }, { order_id: 'o1' }, { invoice_id: 'i1' }]) expect(flow(over), JSON.stringify(over)).toBe(false)
  })
  it('takes a return with a reason and the terms the owner saw, and a discard with the revision alone', () => {
    const body = { edit_revision: 2, digest: 'a'.repeat(64), reason: 'Raise the amount' }
    expect(agreementReturnRequestSchema.safeParse(body).success).toBe(true)
    for (const broken of [{ reason: '  ' }, { digest: undefined }, { edit_revision: 0 }]) expect(agreementReturnRequestSchema.safeParse({ ...body, ...broken }).success).toBe(false)
    expect(agreementDiscardRequestSchema.safeParse({ edit_revision: 2 }).success).toBe(true)
    expect(agreementDiscardRequestSchema.safeParse({}).success).toBe(false)
    expect(AGREEMENT_REFUSALS.approval_not_required).toBe(409)
  })
})

describe('customerAgreementSchema', () => {
  const { catalog_release_id: _r, ...agreed } = terms
  const customerView = { id: id(2), version: 1, status: 'active', issued_at: at, flow: CUSTOMER_AGREEMENT_FLOWS.active, ...agreed }
  it('shows what was agreed and nothing about how it was priced', () => {
    expect(customerAgreementSchema.safeParse(customerView).success).toBe(true)
    for (const secret of [{ guide_minor: 1 }, { floor_minor: 1 }, { seller: { id: 1, display_name: 'x' } }, { approval: null }, { digest: 'a'.repeat(64) }, { edit_revision: 1 }, { catalog_release_id: id(1) }])
      expect(customerAgreementSchema.safeParse({ ...customerView, ...secret }).success, JSON.stringify(secret)).toBe(false)
  })
  it('says whose turn it is without the owner, the seller or a return', () => {
    for (const over of [{ returned: AGREEMENT_FLOWS.draft_returned.returned }, { returned: null }, { stage: 'draft' }, { turn: 'owner' }, { turn: 'seller' }, { next: 'approve' }, { reason: 'returned' }, { reason: 'below_floor' }])
      expect(customerAgreementSchema.safeParse({ ...customerView, flow: { ...customerView.flow, ...over } }).success, JSON.stringify(over)).toBe(false)
  })
  it('never carries a draft, a withdrawn or an ended agreement', () => {
    for (const status of ['draft', 'withdrawn', 'ended', 'superseded']) expect(customerAgreementSchema.safeParse({ ...customerView, status }).success).toBe(false)
  })
  it('answers with the agreement in force and the one still to take effect', () => {
    expect(customerAgreementAnswerSchema.safeParse({ active: customerView, pending: null }).success).toBe(true)
    expect(customerAgreementAnswerSchema.safeParse({ active: null, pending: { ...customerView, status: 'issued' } }).success).toBe(true)
    expect(customerAgreementAnswerSchema.safeParse({ active: null }).success).toBe(false)
  })
})

describe('guide prices', () => {
  const row = { item: 'app:projects', unit: 'month', guide_minor: 20000, floor_minor: 15000, currency: 'SAR', exponent: 2, included: 0 }
  it('keeps the guide at or above the floor, which is not negative', () => {
    expect(guidePriceSchema.safeParse(row).success).toBe(true)
    expect(guidePriceSchema.safeParse({ ...row, guide_minor: 15000 }).success).toBe(true)
    expect(guidePriceSchema.safeParse({ ...row, guide_minor: 14999 }).success).toBe(false)
    expect(guidePriceSchema.safeParse({ ...row, floor_minor: -1 }).success).toBe(false)
  })
  it('prices an application or a unit of capacity, nothing else', () => {
    for (const item of ['app:crm', 'user', 'storage_gb', 'branch']) expect(guidePriceSchema.safeParse({ ...row, item }).success, item).toBe(true)
    for (const item of ['app:', 'app:CRM', 'users', 'storage_mb', 'plan:basic']) expect(guidePriceSchema.safeParse({ ...row, item }).success, item).toBe(false)
  })
  it('replaces the table with one row per item and unit, in one currency', () => {
    const put = (items: object[]) => guidePricePutSchema.safeParse({ items, reason: 'Yearly review' })
    expect(put([row, { ...row, unit: 'year' }, { ...row, item: 'user' }]).success).toBe(true)
    expect(put([row, row]).error?.issues[0]?.message).toBe('guide_price_duplicated')
    expect(put([row, { ...row, item: 'user', currency: 'USD' }]).error?.issues[0]?.message).toBe('guide_price_currency_mixed')
    expect(put([]).success).toBe(true)
    expect(guidePricePutSchema.safeParse({ items: [row] }).success).toBe(false)
  })
  it('lets only a capacity item include a quantity, a whole one', () => {
    for (const item of ['user', 'storage_gb', 'branch']) expect(guidePriceSchema.safeParse({ ...row, item, included: 3 }).success, item).toBe(true)
    expect(guidePriceSchema.safeParse({ ...row, included: 1 }).error?.issues[0]?.message).toBe('guide_price_app_included')
    expect(guidePriceSchema.safeParse({ ...row, item: 'user', included: -1 }).success).toBe(false)
    expect(guidePriceSchema.safeParse({ ...row, item: 'user', included: 1.5 }).success).toBe(false)
    expect(guidePriceSchema.safeParse({ ...row, item: 'user', included: undefined }).success).toBe(false)
    expect(GUIDE_INCLUDED_DEFAULTS).toEqual({ user: 3, storage_gb: 10, branch: 0 })
  })
  it('lists in the {items,total} envelope', () => {
    expect(guidePriceListSchema.safeParse({ items: [row], total: 1, ai_default_units: 500 }).success).toBe(true)
  })
})

describe('workspace slug on a new customer', () => {
  it('takes an address from the slug rule and never beside a workspace', () => {
    expect(customerCreateSchema.parse({ name: 'Acme', slug: ' Acme-Co ' }).slug).toBe('acme-co')
    expect(customerCreateSchema.safeParse({ name: 'Acme' }).success).toBe(true)
    expect(customerCreateSchema.safeParse({ name: 'Acme', slug: 'api' }).success).toBe(false)
    expect(customerCreateSchema.safeParse({ name: 'Acme', slug: 'a' }).success).toBe(false)
    expect(customerCreateSchema.safeParse({ name: 'Acme', slug: 'acme', tenant_id: id(4) }).success).toBe(false)
    expect(customerCreateSchema.safeParse({ name: 'Acme', tenant_id: id(4) }).success).toBe(true)
    expect(customerCreateSchema.safeParse({ name: 'Acme', plan_id: 'x' }).success).toBe(false)
  })
})

describe('refusals, capability and process steps', () => {
  it('lists every refusal once with a status a route can answer', () => {
    expect(AGREEMENT_REFUSAL_CODES).toEqual(Object.keys(AGREEMENT_REFUSALS))
    expect(new Set(AGREEMENT_REFUSAL_CODES).size).toBe(AGREEMENT_REFUSAL_CODES.length)
    for (const status of Object.values(AGREEMENT_REFUSALS)) expect([403, 404, 409, 422]).toContain(status)
    expect(agreementRefusalCodeSchema.safeParse('approval_required').success).toBe(true)
    expect(agreementRefusalCodeSchema.safeParse('quote_expired').success).toBe(false)
    expect(AGREEMENT_REFUSALS).toMatchObject({ approval_required: 409, revision_conflict: 409, change_starts_at_renewal: 422, downgrade_below_usage: 422, trial_ending: 409, usage_unavailable: 409, invalid_billing_period: 422, agreement_end_too_early: 422 })
  })
  it('knows the approval capability and gives it to no role by name', () => {
    expect(vendorCapabilitySchema.parse('vendor.deals.approve')).toBe('vendor.deals.approve')
    expect(VENDOR_ROLES).toContain('owner')
  })
  it('logs the agreement steps as audit actions with their facts', () => {
    const steps = ['created', 'approved', 'returned', 'discarded', 'issued', 'withdrawn', 'activated', 'scheduled', 'deferred', 'ended'].map(step => `agreement.${step}`)
    for (const step of steps) { expect(AUDIT_ACTIONS).toContain(step); expect(PROCESS_STEPS).toContain(step) }
    expect(processChangesSchema.safeParse({ recurring_minor: { from: 50000, to: 80000 }, users: { from: 3, to: 5 }, starts_on: { from: null, to: '2031-02-01' }, app_count: { from: 2, to: 3 } }).success).toBe(true)
    expect(processChangesSchema.safeParse({ limit_key: { from: null, to: 'users.limit' }, limit_used: { from: null, to: 12 }, limit_agreed: { from: null, to: 5 } }).success).toBe(true)
    expect(processChangesSchema.safeParse({ guide_minor: { from: 1, to: 2 } }).success).toBe(false)
  })
  it('puts the agreement on a subscription revision', () => {
    expect(subscriptionRevisionSchema.shape.agreement_id.safeParse(id(2)).success).toBe(true)
    expect(subscriptionRevisionSchema.shape.agreement_id.safeParse(undefined).success).toBe(false)
  })
})
