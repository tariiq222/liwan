import { describe, expect, it } from 'vitest'
import { AGREEMENT_REFUSAL_CODES, type SubscriptionView } from '@liwan/commercial-contracts'
import { AGREEMENT_FLOWS, agreementFlow } from '@liwan/commercial-contracts/testing'
import { dealAgreement, dealRelease, dealTerms, guidePrice } from '../../__tests__/dealFixtures'
import { activeAgreement, agreementBadge, agreementPath, changeDraft, dealFigures, dealRefusal, draftFromTerms, draftTerms, emptyDealDraft, guideOf, issuedFigures, openAgreement, type ChangeBase } from '../vendorAgreements'

const typed = (over: Partial<ReturnType<typeof emptyDealDraft>> = {}) => ({ ...emptyDealDraft(), apps: ['crm'], recurring: '500', ...over })
const changeBase = (over: Partial<ChangeBase> = {}): ChangeBase => ({ terms: dealTerms(), in_trial: false, trial_ends_on: null, renewal_at: '2027-01-01', ...over })
const NOW = new Date('2026-12-20T08:00:00Z')
const subscription = (over: Record<string, unknown> = {}) => ({ state: 'active', renewal_at: '2027-01-01', trial_ends_at: null, applied: { period_start: '2026-11-01', period_end: '2026-12-01' }, current_period: { start: '2026-12-01', end: '2027-01-01' }, ...over }) as unknown as SubscriptionView

describe('an agreement in the lists', () => {
  it('wears the stage the control plane answers with, whatever its status', () => {
    for (const flow of Object.values(AGREEMENT_FLOWS)) expect(agreementBadge(dealAgreement({ flow })).labelKey).toBe(`vendor.agreements.state.${flow.stage}`)
  })
  it('finds the one in progress and the one in force', () => {
    const list = [dealAgreement({ status: 'withdrawn' }), dealAgreement({ status: 'active', version: 2 }), dealAgreement({ status: 'issued', version: 3 })]
    expect(openAgreement(list)?.version).toBe(3); expect(activeAgreement(list)?.version).toBe(2)
    expect(openAgreement(list.slice(0, 2))).toBeUndefined()
  })
  it('builds an encoded path', () => { expect(agreementPath('c/1', 'a 1')).toBe('/customers/c%2F1/agreements/a%201') })
})

describe('the typed deal', () => {
  it('starts with three users and ten gigabytes, and round-trips stored terms', () => {
    expect(emptyDealDraft()).toMatchObject({ users: '3', storage_gb: '10', extra_branches: '0' })
    for (const terms of [dealTerms(), dealTerms({ term_months: null, end_date: '2028-12-31', ai_allowance_units: 40, trial_days: 14, starts: 'renewal', cadence: { unit: 'year', count: 1 } })])
      expect(draftTerms(draftFromTerms(terms), dealRelease, null, NOW)).toEqual({ terms, errors: {} })
  })
  it('starts from a converted agreement with storage a deal can hold, and asks for what it cannot guess', () => {
    const converted = dealAgreement({ origin: 'conversion', seller: null, status: 'active', terms: { ...dealTerms(), apps: [], storage_mb: 1500, extra_branches: 1200, trial_days: 120 } }).terms
    expect(draftFromTerms(converted)).toMatchObject({ apps: [], storage_gb: '2', trial_days: '90' })
    expect(draftTerms(draftFromTerms(converted), dealRelease, null)).toEqual({ terms: null, errors: { apps: 'vendor.agreements.invalid.apps', extra_branches: 'vendor.agreements.invalid.extra_branches' } })
    expect(draftFromTerms({ ...converted, storage_mb: 0 }).storage_gb).toBe('1')
  })
  it('starts a change without the setup fee already billed, and keeps the one a trial has not billed yet', () => {
    expect(changeDraft(changeBase()).setup_fee).toBe('0')
    expect(changeDraft(changeBase({ in_trial: true })).setup_fee).toBe('200.00')
  })
  it('refuses an end that leaves less than one cycle after billing starts', () => {
    const at = (end_date: string, base: ChangeBase | null, over = {}) => draftTerms({ ...draftFromTerms(dealTerms()), ends_by: 'date', end_date, ...over }, dealRelease, base, NOW).errors
    const early = { end_date: 'vendor.commercialErrors.agreement_end_too_early' }
    expect(at('2027-01-19', null)).toEqual(early); expect(at('2027-01-20', null)).toEqual({})
    expect(at('2027-02-02', null, { trial_days: '14' })).toEqual(early); expect(at('2027-02-03', null, { trial_days: '14' })).toEqual({})
    expect(at('2027-01-31', changeBase(), { starts: 'renewal' })).toEqual(early); expect(at('2027-02-01', changeBase(), { starts: 'renewal' })).toEqual({})
    const trial = changeBase({ in_trial: true, trial_ends_on: '2026-12-28' })
    expect(at('2027-01-27', trial)).toEqual(early); expect(at('2027-01-28', trial)).toEqual({})
  })
  it('reads Arabic digits and whole gigabytes', () => {
    expect(draftTerms(typed({ users: '١٢', storage_gb: '٢٠', recurring: '١٢٥٠٫٥٠' }), dealRelease, null).terms).toMatchObject({ users: 12, storage_mb: 20480, recurring_minor: 125050 })
  })
  it.each([
    ['apps', { apps: [] }], ['users', { users: '0' }], ['users', { users: '' }], ['storage_mb', { storage_gb: '1.5' }], ['extra_branches', { extra_branches: '1001' }], ['ai_allowance_units', { ai_allowance_units: 'x' }],
    ['recurring_minor', { recurring: '' }], ['recurring_minor', { recurring: '12,50' }], ['setup_fee_minor', { setup_fee: '' }], ['cadence', { cadence_count: '13' }], ['term_months', { term_months: '' }], ['term_months', { term_months: '121' }],
    ['end_date', { ends_by: 'date' as const }], ['trial_days', { trial_days: '91' }],
  ])('puts a bad value at its own field only: %s %j', (field, over) => {
    const { terms, errors } = draftTerms(typed(over), dealRelease, null)
    expect(terms).toBeNull()
    expect(errors).toEqual({ [field]: `vendor.agreements.invalid.${field}` })
  })
  it('says which applications cannot be sold together or alone', () => {
    expect(draftTerms(typed({ apps: ['sales'] }), dealRelease, null).errors.apps).toBe('vendor.commercialErrors.dependency_missing')
    expect(draftTerms(typed({ apps: ['crm', 'hr'] }), dealRelease, null).errors.apps).toBe('vendor.commercialErrors.app_conflict')
  })
  it('refuses a reduction that asks to start now, outside a trial only', () => {
    const base = changeBase()
    const less = draftFromTerms(dealTerms({ users: 4 }))
    expect(draftTerms(less, dealRelease, base).errors).toEqual({ starts: 'vendor.commercialErrors.change_starts_at_renewal' })
    expect(draftTerms({ ...less, starts: 'renewal' }, dealRelease, base).errors).toEqual({})
    expect(draftTerms(less, dealRelease, { ...base, in_trial: true }).errors).toEqual({})
  })
})

describe('the figures shown before confirming', () => {
  it('a first deal bills the recurring amount and the setup fee, on a day the invoice writes', () => {
    expect(dealFigures(dealTerms(), null, null, NOW)).toEqual({ kind: 'first', first_invoice_minor: 70000, due_now_minor: 70000, due_on: null, starts_on: null })
  })
  it('a trial bills the same at its end and nothing now', () => {
    expect(dealFigures(dealTerms({ trial_days: 14 }), null, null, NOW)).toEqual({ kind: 'trial', first_invoice_minor: 70000, due_now_minor: 0, due_on: '2027-01-03', starts_on: '2026-12-20' })
  })
  it('says the due amount is unknown rather than failing when no paid period is left to count in', () => {
    for (const current_period of [{ start: '2026-11-01', end: '2026-12-01' }, null])
      expect(dealFigures(dealTerms({ recurring_minor: 81000 }), dealTerms(), subscription({ current_period }), NOW)).toEqual({ kind: 'increase', first_invoice_minor: null, due_now_minor: null, due_on: null, starts_on: null })
  })
  it('an increase now bills the difference for the days left of the paid period', () => {
    // 12 of the 31 days of the period are left on 20 December: 31000 * 12 / 31.
    expect(dealFigures(dealTerms({ recurring_minor: 81000, setup_fee_minor: 0 }), dealTerms(), subscription(), NOW)).toEqual({ kind: 'increase', first_invoice_minor: null, due_now_minor: 12000, due_on: null, starts_on: null })
    expect(dealFigures(dealTerms(), dealTerms(), subscription(), NOW)).toMatchObject({ kind: 'increase', due_now_minor: 20000, starts_on: null })
  })
  it('a change at renewal bills nothing before that day, then the new amount with its fee', () => {
    expect(dealFigures(dealTerms({ starts: 'renewal' }), dealTerms(), subscription(), NOW)).toEqual({ kind: 'renewal', first_invoice_minor: 70000, due_now_minor: 0, due_on: '2027-01-01', starts_on: '2027-01-01' })
  })
  it('a change inside a trial bills nothing now and its first invoice on the last day', () => {
    expect(dealFigures(dealTerms({ users: 9 }), dealTerms(), subscription({ state: 'trialing', trial_ends_at: '2026-12-27T21:00:00.000Z' }), NOW)).toEqual({ kind: 'trial_change', first_invoice_minor: 70000, due_now_minor: 0, due_on: '2026-12-28', starts_on: '2026-12-20' })
  })
  it('an issued agreement asks what its order or invoice stored, whatever the day makes of its terms', () => {
    const amount = { currency: 'SAR', exponent: 2, minor: 31000 }, pay = agreementFlow({ stage: 'issued', turn: 'customer', next: 'pay', on: '2026-12-17', amount })
    const increase = dealFigures(dealTerms({ recurring_minor: 81000, setup_fee_minor: 0 }), dealTerms(), subscription(), NOW)
    expect(increase.due_now_minor).toBe(12000)
    expect(issuedFigures(increase, pay)).toEqual({ kind: 'increase', first_invoice_minor: null, due_now_minor: 31000, due_on: '2026-12-17', starts_on: null })
    expect(issuedFigures(increase, agreementFlow({ stage: 'issued', turn: 'finance', next: 'review_transfer', reason: 'transfer_under_review', amount }))).toMatchObject({ due_now_minor: 31000, due_on: null })
    expect(issuedFigures(dealFigures(dealTerms(), null, null, NOW), pay)).toMatchObject({ kind: 'first', first_invoice_minor: 31000, due_now_minor: 31000, due_on: '2026-12-17' })
    const renewal = dealFigures(dealTerms({ starts: 'renewal' }), dealTerms(), subscription(), NOW)
    expect(issuedFigures(renewal, AGREEMENT_FLOWS.scheduled)).toEqual(renewal)
    expect(issuedFigures(renewal, pay)).toMatchObject({ first_invoice_minor: 31000, due_now_minor: 31000, due_on: '2026-12-17', starts_on: '2027-01-01' })
  })
})

describe('the guide price of a deal', () => {
  const book = [guidePrice('app:crm', 20000, 15000), guidePrice('user', 3000, 2500, 3), guidePrice('storage_gb', 100, 50, 10), guidePrice('branch', 5000, 4000)]
  it('is the contract sum beyond the included quantities', () => {
    expect(guideOf(dealTerms(), book)).toEqual({ guide_minor: 20000 + 2 * 3000 + 10 * 100, floor_minor: 15000 + 2 * 2500 + 10 * 50 })
  })
  it('is unknown when the table is empty or in another currency', () => {
    expect(guideOf(dealTerms(), [])).toEqual({ guide_minor: null, floor_minor: null })
    expect(guideOf(dealTerms(), book.map(row => ({ ...row, currency: 'USD' })))).toEqual({ guide_minor: null, floor_minor: null })
  })
})

describe('a refusal of the control plane', () => {
  const refused = (code: string, over: Record<string, unknown> = {}) => dealRefusal({ status: 409, data: { data: { code, ...over } } })
  it('has words for every code of the contract', () => {
    for (const code of AGREEMENT_REFUSAL_CODES) expect(refused(code).key, code).toBe(`vendor.commercialErrors.${code}`)
  })
  it('belongs to a field when the code or the answer names one', () => {
    expect(refused('app_not_sellable').field).toBe('apps'); expect(refused('change_starts_at_renewal').field).toBe('starts'); expect(refused('workspace_slug_unavailable').field).toBe('slug')
    expect(refused('invalid', { field: 'terms.users' })).toMatchObject({ field: 'users', key: 'vendor.agreements.invalid.users' })
    expect(refused('invalid', { field: 'terms.cadence.count' }).field).toBe('cadence')
    expect(refused('agreement_open').field).toBeUndefined()
  })
  it('says how much is used when the deal asks for less', () => {
    expect(refused('downgrade_below_usage', { field: 'users.limit', detail: { used: '12' } })).toMatchObject({ field: 'users', key: 'vendor.agreements.belowUsage', params: { used: '12' } })
    expect(refused('downgrade_below_usage', { field: 'storage.limit_mb', detail: { used: '10280' } })).toMatchObject({ field: 'storage_mb', key: 'vendor.agreements.belowUsage', params: { used: '11 GB' } })
    expect(refused('downgrade_below_usage', { field: 'storage.limit_mb' })).toMatchObject({ field: 'storage_mb', key: 'vendor.commercialErrors.downgrade_below_usage' })
  })
  it('marks an agreement that moved on, which offers the newer version', () => {
    for (const code of ['revision_conflict', 'approval_not_required', 'agreement_not_draft', 'agreement_not_issued', 'agreement_paid']) expect(refused(code).movedOn, code).toBe(true)
    expect(refused('approval_required').movedOn).toBe(false)
  })
})
