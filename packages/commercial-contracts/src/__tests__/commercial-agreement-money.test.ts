import { describe, expect, it } from 'vitest'
import { addCadence, approvalReason, changeDueMinor, changeStartRefusal, decreaseMustWaitForRenewal, endsTooEarly, firstInvoiceTotalMinor, GUIDE_INCLUDED_DEFAULTS, guideAndFloorMinor, increaseDueMinor, needsApproval, periodBounds, type AgreementTerms, type GuideBook } from '../index.js'

const terms: AgreementTerms = {
  catalog_release_id: '00000000-0000-4000-8000-000000000001', apps: ['projects', 'crm'], users: 3, storage_mb: 10240, extra_branches: 0, ai_allowance_units: null, trial_days: 0,
  cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 50000, setup_fee_minor: 100000, currency: 'SAR', exponent: 2, starts: 'now',
}
const withTerms = (change: Partial<AgreementTerms>): AgreementTerms => ({ ...terms, ...change })
const period = { start: '2031-01-01', end: '2031-02-01' }

// One test per row of the money table of the design (partF-design.md section 2).
describe('money table', () => {
  it('first deal without a trial: the cycle amount plus the setup fee', () => {
    expect(firstInvoiceTotalMinor(terms)).toBe(150000)
  })
  it('first deal with a trial: the same total, the trial only moves the due day', () => {
    expect(firstInvoiceTotalMinor(withTerms({ trial_days: 7 }))).toBe(150000)
  })
  it('a change inside a trial owes nothing now and reissues the open first invoice from the new terms', () => {
    const changed = withTerms({ trial_days: 7, recurring_minor: 80000 })
    expect(increaseDueMinor({ from: terms, to: changed, effective_date: '2031-01-05', period, in_trial: true })).toBe(0)
    expect(firstInvoiceTotalMinor(changed)).toBe(180000)
  })
  it('an increase owes the rise for the days left of the paid period, rounded half up', () => {
    // (80000 - 50000) x 11 / 31 = 10645.16: 21 January to the renewal on 1 February is 11 days of 31.
    expect(increaseDueMinor({ from: terms, to: withTerms({ recurring_minor: 80000 }), effective_date: '2031-01-21', period, in_trial: false })).toBe(10645)
  })
  it('an increase before the paid period starts owes the whole rise', () => {
    const rise = { from: terms, to: withTerms({ recurring_minor: 80000 }), period, in_trial: false }
    expect(increaseDueMinor({ ...rise, effective_date: '2030-12-20' })).toBe(30000)
    expect(increaseDueMinor({ ...rise, effective_date: '2031-01-01' })).toBe(30000)
  })
  it('a decrease owes nothing now, waits for the renewal day, and is refused as a change that starts now', () => {
    const lower = withTerms({ recurring_minor: 50000 })
    const higher = withTerms({ recurring_minor: 80000 })
    expect(increaseDueMinor({ from: higher, to: lower, effective_date: '2031-01-21', period, in_trial: false })).toBe(0)
    expect(decreaseMustWaitForRenewal(higher, lower)).toBe(true)
    expect(changeStartRefusal({ from: higher, to: lower, in_trial: false })).toBe('change_starts_at_renewal')
    expect(changeStartRefusal({ from: higher, to: { ...lower, starts: 'renewal' }, in_trial: false })).toBeNull()
    expect(changeStartRefusal({ from: higher, to: lower, in_trial: true })).toBeNull()
  })
  it('a renewal runs the same cycle from the anchor: a yearly 960000 renews on 15 March', () => {
    const yearly = withTerms({ cadence: { unit: 'year', count: 1 }, recurring_minor: 960000 })
    expect(periodBounds('2027-03-15', yearly.cadence, '2027-03-15')).toEqual({ start: '2027-03-15', end: '2028-03-15' })
    expect(periodBounds('2027-03-15', yearly.cadence, '2028-03-15')).toEqual({ start: '2028-03-15', end: '2029-03-15' })
    expect(addCadence('2027-03-15', yearly.cadence, 1)).toBe('2028-03-15')
  })
  it('a return pays a new full period from the payment day, with no credit for the old one', () => {
    expect(firstInvoiceTotalMinor(withTerms({ setup_fee_minor: 0 }))).toBe(50000)
    expect(addCadence('2027-03-15', terms.cadence, 1)).toBe('2027-04-15')
  })
})

describe('increaseDueMinor', () => {
  it('rounds a half up', () => {
    expect(increaseDueMinor({ from: withTerms({ recurring_minor: 0 }), to: withTerms({ recurring_minor: 1 }), effective_date: '2031-01-02', period: { start: '2031-01-01', end: '2031-01-03' }, in_trial: false })).toBe(1)
  })
  it('owes nothing for a change that does not raise the amount, whatever else it adds', () => {
    const more = withTerms({ users: 10, apps: ['projects', 'crm', 'hr'] })
    expect(increaseDueMinor({ from: terms, to: more, effective_date: '2031-01-21', period, in_trial: false })).toBe(0)
  })
  it('refuses a day after the end of the period', () => {
    expect(() => increaseDueMinor({ from: terms, to: withTerms({ recurring_minor: 80000 }), effective_date: '2031-02-02', period, in_trial: false })).toThrow()
  })
})

describe('changeDueMinor', () => {
  const due = (to: Partial<AgreementTerms>, in_trial = false) => changeDueMinor({ from: terms, to: withTerms(to), effective_date: '2031-01-21', period, in_trial })
  it('adds the setup fee of the new terms to the rise, whole, and asks for it alone when nothing rises', () => {
    expect(due({ recurring_minor: 80000, setup_fee_minor: 20000 })).toBe(30645)
    expect(due({ users: 5, setup_fee_minor: 20000 })).toBe(20000)
    expect(due({ users: 5, setup_fee_minor: 0 })).toBe(0)
  })
  it('asks nothing inside a trial', () => { expect(due({ recurring_minor: 80000, setup_fee_minor: 20000 }, true)).toBe(0) })
})

describe('endsTooEarly', () => {
  const ends = (end_date: string | null, change: Partial<AgreementTerms> = {}) => endsTooEarly(withTerms({ end_date, ...change }), '2031-01-31')
  it('leaves at least one whole cycle after billing starts', () => {
    expect([ends('2031-02-27'), ends('2031-02-28'), ends(null)]).toEqual([true, false, false])
    expect([ends('2032-01-30', { cadence: { unit: 'year', count: 1 } }), ends('2032-01-31', { cadence: { unit: 'year', count: 1 } })]).toEqual([true, false])
  })
})

describe('decreaseMustWaitForRenewal', () => {
  const waits = (change: Partial<AgreementTerms>) => decreaseMustWaitForRenewal(terms, withTerms(change))
  it('waits when the total falls, an application leaves, a limit falls or the cadence changes', () => {
    expect(waits({ recurring_minor: 49999 })).toBe(true)
    expect(waits({ apps: ['projects'] })).toBe(true)
    expect(waits({ apps: ['projects', 'hr'] })).toBe(true)
    expect(waits({ users: 2 })).toBe(true)
    expect(waits({ storage_mb: 9216 })).toBe(true)
    expect(decreaseMustWaitForRenewal(withTerms({ extra_branches: 2 }), withTerms({ extra_branches: 1 }))).toBe(true)
    expect(waits({ cadence: { unit: 'year', count: 1 } })).toBe(true)
    expect(waits({ cadence: { unit: 'month', count: 3 } })).toBe(true)
  })
  it('lets an increase, an added application and an unchanged deal apply after payment', () => {
    expect(waits({})).toBe(false)
    expect(waits({ recurring_minor: 50001 })).toBe(false)
    expect(waits({ apps: ['crm', 'projects', 'hr'], users: 4, storage_mb: 11264, extra_branches: 1 })).toBe(false)
    expect(waits({ apps: ['crm', 'projects'] })).toBe(false)
  })
  it('treats the AI allowance as a limit only once it is set: lowered, or handed back to the default, is a fall', () => {
    const ai = (from: number | null, to: number | null) => decreaseMustWaitForRenewal(withTerms({ ai_allowance_units: from }), withTerms({ ai_allowance_units: to }))
    expect(ai(1000, 999)).toBe(true)
    expect(ai(1000, null)).toBe(true)
    expect(ai(1000, 1000)).toBe(false)
    expect(ai(1000, 2000)).toBe(false)
    expect(ai(null, 1000)).toBe(false)
    expect(ai(null, null)).toBe(false)
  })
})

describe('changeStartRefusal', () => {
  it('refuses nothing that is not a decrease', () => {
    expect(changeStartRefusal({ from: terms, to: withTerms({ recurring_minor: 80000 }), in_trial: false })).toBeNull()
  })
})

describe('guide price and floor', () => {
  const { user, storage_gb, branch } = GUIDE_INCLUDED_DEFAULTS
  const row = (item: string, guide_minor: number, floor_minor: number, included = 0, unit: 'month' | 'year' = 'month') => ({ item, unit, guide_minor, floor_minor, included, currency: 'SAR', exponent: 2 })
  const book: GuideBook = [row('app:projects', 20000, 15000), row('app:crm', 30000, 20000), row('user', 5000, 4000, user), row('storage_gb', 1000, 800, storage_gb), row('branch', 7000, 5000, branch)]
  it('prices each application once, and users, storage and branches only beyond what is included', () => {
    // 3 users and 10 GB are included: guide 20000 + 30000, floor 15000 + 20000
    expect(guideAndFloorMinor(terms, book)).toEqual({ guide_minor: 50000, floor_minor: 35000 })
    expect(guideAndFloorMinor(withTerms({ extra_branches: 2 }), book)).toEqual({ guide_minor: 64000, floor_minor: 45000 })
  })
  it('prices a quantity exactly at, below and above the included one', () => {
    const users = (n: number) => guideAndFloorMinor(withTerms({ users: n }), book)
    expect(users(3)).toEqual({ guide_minor: 50000, floor_minor: 35000 }) // at: nothing extra
    expect(users(1)).toEqual({ guide_minor: 50000, floor_minor: 35000 }) // below: never negative
    expect(users(4)).toEqual({ guide_minor: 55000, floor_minor: 39000 }) // above: one user
    expect(users(13)).toEqual({ guide_minor: 100000, floor_minor: 75000 })
    const storage = (gb: number) => guideAndFloorMinor(withTerms({ storage_mb: gb * 1024 }), book)
    expect(storage(10)).toEqual({ guide_minor: 50000, floor_minor: 35000 })
    expect(storage(1)).toEqual({ guide_minor: 50000, floor_minor: 35000 })
    expect(storage(11)).toEqual({ guide_minor: 51000, floor_minor: 35800 })
    expect(storage(15000 / 1024)).toEqual({ guide_minor: 55000, floor_minor: 39000 }) // 14.6 GB, as a converted agreement may hold: 15
    const withIncludedBranches: GuideBook = book.map(p => (p.item === 'branch' ? { ...p, included: 2 } : p))
    const branches = (n: number) => guideAndFloorMinor(withTerms({ extra_branches: n }), withIncludedBranches).guide_minor
    expect([branches(1), branches(2), branches(3)]).toEqual([50000, 50000, 57000])
  })
  it('takes the included quantity from the row, not from the code', () => {
    const none: GuideBook = book.map(p => ({ ...p, included: 0 }))
    // 20000 + 30000 + 3 x 5000 + 10 x 1000
    expect(guideAndFloorMinor(terms, none)).toEqual({ guide_minor: 75000, floor_minor: 55000 })
  })
  it('multiplies by the cadence count at the price of the cadence unit', () => {
    expect(guideAndFloorMinor(withTerms({ cadence: { unit: 'month', count: 3 } }), book)).toEqual({ guide_minor: 150000, floor_minor: 105000 })
    const yearly: GuideBook = book.map(p => ({ ...p, unit: 'year' as const, guide_minor: p.guide_minor * 10, floor_minor: p.floor_minor * 10 }))
    expect(guideAndFloorMinor(withTerms({ cadence: { unit: 'year', count: 1 } }), yearly)).toEqual({ guide_minor: 500000, floor_minor: 350000 })
  })
  it('knows nothing when a priced item is missing, and a branch price is needed only for a branch', () => {
    expect(guideAndFloorMinor(withTerms({ apps: ['projects', 'hr'] }), book)).toEqual({ guide_minor: null, floor_minor: null })
    expect(guideAndFloorMinor(terms, book.filter(p => p.item !== 'branch')).guide_minor).toBe(50000)
    expect(guideAndFloorMinor(withTerms({ extra_branches: 1 }), book.filter(p => p.item !== 'branch')).guide_minor).toBeNull()
    expect(guideAndFloorMinor(withTerms({ cadence: { unit: 'year', count: 1 } }), book).guide_minor).toBeNull()
    expect(guideAndFloorMinor(terms, []).floor_minor).toBeNull()
  })
  it('refuses a price in another currency', () => {
    expect(() => guideAndFloorMinor(terms, book.map(p => ({ ...p, currency: 'USD' })))).toThrowError(expect.objectContaining({ code: 'currency_mismatch' }))
  })
  it('needs approval below the floor or with a missing price, and not at the floor', () => {
    const allowed = (ai_allowance_units: number | null) => needsApproval(withTerms({ ai_allowance_units }), book, 500)
    expect([allowed(null), allowed(0), allowed(500), allowed(501)]).toEqual([false, false, false, true])
    expect(needsApproval(withTerms({ recurring_minor: 34999 }), book, 500)).toBe(true)
    expect(needsApproval(withTerms({ recurring_minor: 35000 }), book, 500)).toBe(false)
    expect(needsApproval(withTerms({ recurring_minor: 0 }), book, 500)).toBe(true)
    expect(needsApproval(withTerms({ recurring_minor: 99999999 }), [], 500)).toBe(true)
    const why = (over: object, prices = book) => approvalReason(withTerms(over), prices, 500)
    expect([why({}, []), why({ recurring_minor: 34999 }), why({ ai_allowance_units: 501 }), why({ recurring_minor: 35000 })]).toEqual(['no_guide_price', 'below_floor', 'ai_above_default', null])
  })
})
