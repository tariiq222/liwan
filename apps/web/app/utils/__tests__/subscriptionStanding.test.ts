import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { cancelBlockedBy, subscriptionStanding } from '../subscriptionStanding'
import { isFirstInvoice } from '../subscription'
import { CUSTOMER_AGREEMENT_FLOWS as FLOWS } from '@liwan/commercial-contracts/testing'

const NOW = new Date('2027-01-10T08:00:00.000Z')
// The trial ends on the Riyadh day 2027-01-15 (21:00 UTC on the 14th is already the 15th there), so the first invoice starts that day.
const TRIAL_END = '2027-01-14T21:00:00.000Z'
const money = { currency: 'SAR', exponent: 2, minor: 345_000 }
const invoice = (over: Record<string, unknown> = {}) => ({ id: 'inv-1', order_id: 'order-1', kind: 'renewal' as const, status: 'issued' as const, total: money, period_start: '2027-01-15', due_at: TRIAL_END, ...over })
const stand = (state: 'trialing' | 'suspended' | 'cancelled' | 'active' | 'past_due', trialEndsAt: string | null, invoices: ReturnType<typeof invoice>[] | null, underReview = false, extra: Record<string, unknown> = {}) =>
  subscriptionStanding({ sub: { state, trial_ends_at: trialEndsAt, ...extra }, invoices, underReview, now: NOW })
const back = (offer: typeof FLOWS[keyof typeof FLOWS]) => subscriptionStanding({ sub: { state: 'cancelled', trial_ends_at: null }, invoices: [], underReview: false, offer, now: NOW })!

describe('which invoice is the first one after a trial', () => {
  it('is the renewal whose period starts on the Riyadh day the trial ended', () => {
    expect(isFirstInvoice({ trial_ends_at: TRIAL_END }, invoice())).toBe(true)
    expect(isFirstInvoice({ trial_ends_at: TRIAL_END }, invoice({ period_start: '2027-02-15' }))).toBe(false)
    expect(isFirstInvoice({ trial_ends_at: TRIAL_END }, invoice({ kind: 'change' }))).toBe(false)
    expect(isFirstInvoice({ trial_ends_at: null }, invoice())).toBe(false)
    expect(isFirstInvoice(null, null)).toBe(false)
  })
})

describe('the standing of the subscription, one state at a time', () => {
  it('trial running, more than 7 days out: the end date, and that the invoice comes 7 days before it', () => {
    const standing = stand('trialing', '2027-01-24T21:00:00.000Z', [])!
    expect(standing).toMatchObject({ kind: 'trial', group: 'trial', bodyKey: 'invoiceSoon', end: '2027-01-24T21:00:00.000Z', actions: [] })
  })
  it('trial running inside the last 7 days with no invoice: it promises none and points to sales', () => {
    expect(stand('trialing', TRIAL_END, [])).toMatchObject({ kind: 'trial', bodyKey: 'noInvoice', actions: ['contact'] })
  })
  it('a reader that cannot read billing is not told that no invoice exists', () => {
    expect(stand('trialing', TRIAL_END, null)).toMatchObject({ kind: 'trial', bodyKey: 'invoiceSoon' })
  })
  it('first invoice open: amount, due day, the end of the trial, and the action to pay', () => {
    expect(stand('trialing', TRIAL_END, [invoice()])).toMatchObject({ kind: 'trial_invoice', group: 'invoice', amount: money, due: TRIAL_END, end: TRIAL_END, invoice: { id: 'inv-1', order_id: 'order-1' }, actions: ['pay', 'invoice'] })
  })
  it('the warning tone starts 3 days before the end', () => {
    expect(stand('trialing', '2027-01-20T21:00:00.000Z', [invoice({ period_start: '2027-01-21' })])!.tone).toBe('info')
    expect(stand('trialing', '2027-01-12T21:00:00.000Z', [invoice({ period_start: '2027-01-13' })])!.tone).toBe('warning')
  })
  it('a transfer under review says so and asks nothing, in the trial and after it', () => {
    for (const state of ['trialing', 'suspended'] as const) expect(stand(state, TRIAL_END, [invoice()], true)).toMatchObject({ kind: 'review', group: 'review', actions: ['invoice'] })
  })
  it('stopped for the first invoice: read-only, pay to reopen, and the day the control plane voids it', () => {
    const standing = stand('suspended', TRIAL_END, [invoice()], false, { first_invoice_void_on: '2027-02-14' })!
    expect(standing).toMatchObject({ kind: 'stopped_first', group: 'stoppedFirst', bodyKey: 'body', voidOn: '2027-02-14', amount: money, actions: ['pay', 'invoice', 'export'] })
  })
  it('says nothing about voiding when the control plane names no day', () => {
    expect(stand('suspended', TRIAL_END, [invoice()], false, { first_invoice_void_on: null })).toMatchObject({ kind: 'stopped_first', bodyKey: 'bodyNoVoid', voidOn: null })
    expect(stand('suspended', TRIAL_END, [invoice()])).toMatchObject({ bodyKey: 'bodyNoVoid', voidOn: null })
  })
  it('owing for a period already used is a state of its own: the amount, the due day, pay', () => {
    for (const state of ['active', 'suspended'] as const) {
      expect(stand(state, null, [invoice({ period_start: '2026-12-01' })], false, { used_period_unpaid: true }), state).toMatchObject({ kind: 'used_period', group: 'usedPeriod', amount: money, due: TRIAL_END, actions: expect.arrayContaining(['pay', 'invoice']) })
    }
    expect(stand('suspended', null, [invoice()], false, { used_period_unpaid: true })!.tone).toBe('error')
    expect(stand('active', null, [invoice()], false, { used_period_unpaid: true })!.tone).toBe('warning')
    // Under review it asks nothing; with nothing open there is nothing to name.
    expect(stand('active', null, [invoice()], true, { used_period_unpaid: true })!.kind).toBe('review')
    expect(stand('active', null, [], false, { used_period_unpaid: true })).toBeNull()
  })
  it('names the subscription invoice, never an unpaid AI top-up beside it', () => {
    const topup = invoice({ id: 'inv-topup', order_id: 'order-topup', total: { currency: 'SAR', exponent: 2, minor: 5000 }, due_at: '2027-01-01T00:00:00.000Z', period_start: '2027-01-01', lines: [{ kind: 'ai_topup' }, { kind: 'tax' }] })
    const own = invoice({ lines: [{ kind: 'app' }, { kind: 'tax' }] })
    expect(stand('trialing', TRIAL_END, [topup, own])).toMatchObject({ kind: 'trial_invoice', invoice: { id: 'inv-1' }, amount: money })
    expect(stand('suspended', TRIAL_END, [topup, own])).toMatchObject({ invoice: { id: 'inv-1' } })
    // A top-up alone is not something the subscription owes.
    expect(stand('suspended', TRIAL_END, [topup])).toMatchObject({ kind: 'stopped_none' })
    expect(cancelBlockedBy({ sub: { used_period_unpaid: true }, invoices: [topup, own] })).toEqual({ id: 'inv-1' })
  })
  it('points a cancel the control plane refuses to the invoice, by the field and not by guessing', () => {
    expect(cancelBlockedBy({ sub: { used_period_unpaid: true }, invoices: [invoice()] })).toEqual({ id: 'inv-1' })
    expect(cancelBlockedBy({ sub: { used_period_unpaid: false }, invoices: [invoice()] })).toBeNull()
    expect(cancelBlockedBy({ sub: {}, invoices: [invoice()] })).toBeNull()
    expect(cancelBlockedBy({ sub: { used_period_unpaid: true }, invoices: null })).toBeNull()
  })
  it('stopped for an ordinary renewal: pay to reopen, with no void day', () => {
    expect(stand('suspended', null, [invoice({ period_start: '2027-02-15' })])).toMatchObject({ kind: 'stopped', group: 'stopped', voidOn: null, actions: ['pay', 'invoice', 'export'] })
  })
  it('stopped with no open invoice: export, and sales to reopen', () => {
    expect(stand('suspended', TRIAL_END, [])).toMatchObject({ kind: 'stopped_none', actions: ['export', 'contact'] })
  })
  it('cancelled: read-only with export, and sales to come back, whatever an old invoice says', () => {
    expect(stand('cancelled', TRIAL_END, [invoice({ status: 'void' })])).toMatchObject({ kind: 'ended', group: 'ended', actions: ['contact', 'export'] })
  })
  it('cancelled with a new agreement: what to pay, by when and with what button, then what is on its way', () => {
    expect(back(FLOWS.pay)).toMatchObject({ kind: 'ended', titleKey: 'titleOffer', bodyKey: 'bodyOffer', amount: FLOWS.pay.amount, due: FLOWS.pay.on, invoice: { id: FLOWS.pay.invoice_id, order_id: FLOWS.pay.order_id }, actions: ['pay', 'invoice', 'export'] })
    expect(back(FLOWS.under_review)).toMatchObject({ kind: 'ended', bodyKey: 'bodyReview', actions: ['invoice', 'export'] })
    expect(back(FLOWS.preparing)).toMatchObject({ kind: 'ended', bodyKey: 'bodyPreparing', actions: ['export'] })
    // Money given back, or a workspace scheduled for deletion, leaves the sales team as the way back.
    for (const flow of [FLOWS.refunded, FLOWS.ending]) expect(back(flow)).toMatchObject({ kind: 'ended', bodyKey: 'body', actions: ['contact', 'export'] })
  })
  it('an active subscription has nothing to say', () => {
    expect(stand('active', null, [])).toBeNull()
  })
})

describe('the texts of every state are whole', () => {
  const cases = [
    ['trial', () => stand('trialing', '2027-01-24T21:00:00.000Z', [])],
    ['trial, no invoice', () => stand('trialing', TRIAL_END, [])],
    ['first invoice open', () => stand('trialing', TRIAL_END, [invoice()])],
    ['under review', () => stand('trialing', TRIAL_END, [invoice()], true)],
    ['stopped first', () => stand('suspended', TRIAL_END, [invoice()], false, { first_invoice_void_on: '2027-02-14' })],
    ['stopped first, no void day', () => stand('suspended', TRIAL_END, [invoice()])],
    ['used period unpaid', () => stand('active', null, [invoice()], false, { used_period_unpaid: true })],
    ['used period, not yet due', () => stand('active', null, [invoice({ due_at: '2027-03-01T00:00:00.000Z' })], false, { used_period_unpaid: true })],
    ['past due', () => stand('past_due', null, [invoice()], false, { grace_ends_at: '2027-01-17T21:00:00.000Z' })],
    ['past due, no invoice', () => stand('past_due', null, [], false, { grace_ends_at: '2027-01-17T21:00:00.000Z' })],
    ['past due, no grace', () => stand('past_due', null, [invoice()])],
    ['past due, nothing known', () => stand('past_due', null, [])],
    ['stopped, invoices unreadable', () => stand('suspended', null, null)],
    ['trial past its end', () => stand('trialing', '2027-01-05T21:00:00.000Z', [])],
    ['trial past its end, invoice open', () => stand('trialing', '2027-01-05T21:00:00.000Z', [invoice({ period_start: '2027-01-06', due_at: '2027-01-12T21:00:00.000Z' })])],
    ['stopped renewal', () => stand('suspended', null, [invoice({ period_start: '2027-02-15' })])],
    ['stopped, nothing to pay', () => stand('suspended', TRIAL_END, [])],
    ['ended', () => stand('cancelled', null, [])],
    ['ended, new agreement to pay', () => back(FLOWS.pay)],
    ['ended, transfer under review', () => back(FLOWS.under_review)],
    ['ended, new agreement on its way', () => back(FLOWS.preparing)],
  ] as const
  for (const lang of ['ar', 'en'] as const) {
    const texts = JSON.parse(readFileSync(resolve(import.meta.dirname, `../../../i18n/locales/${lang}/subscription.json`), 'utf8')).subscription.standing
    it.each(cases)(`${lang}: %s fills every placeholder of its title and body`, (_name, make) => {
      const standing = make()!
      const supplied = new Set(Object.entries({ end: standing.end, due: standing.due, voidOn: standing.voidOn, amount: standing.amount }).filter(([, value]) => value).map(([key]) => key))
      for (const part of [standing.titleKey, standing.bodyKey]) {
        const text: string = texts[standing.group][part]
        expect(typeof text, `${standing.group}.${part}`).toBe('string')
        const wanted = [...text.matchAll(/\{(\w+)\}/g)].map(match => match[1]!)
        expect(wanted.filter(name => !supplied.has(name)), `${lang} ${standing.group}.${part}`).toEqual([])
      }
    })
  }
})

describe('B8: the states the page used to leave silent or wrong', () => {
  const NOW8 = new Date('2027-01-10T08:00:00.000Z')
  const at = (over: Record<string, unknown>) => ({ sub: { state: 'active', trial_ends_at: null }, invoices: [invoice({ period_start: '2027-01-01' })], underReview: false, now: NOW8, ...over }) as Parameters<typeof subscriptionStanding>[0]
  it('past_due is a state of its own: the amount, the day the grace ends, pay', () => {
    const standing = subscriptionStanding(at({ sub: { state: 'past_due', trial_ends_at: null, grace_ends_at: '2027-01-17T21:00:00.000Z' } }))!
    expect(standing).toMatchObject({ kind: 'past_due', group: 'pastDue', bodyKey: 'body', end: '2027-01-17T21:00:00.000Z', amount: money, actions: ['pay', 'invoice'] })
    expect(subscriptionStanding(at({ sub: { state: 'past_due', trial_ends_at: null, grace_ends_at: '2027-01-12T21:00:00.000Z' } }))!.tone).toBe('error')
    expect(subscriptionStanding(at({ sub: { state: 'past_due', trial_ends_at: null, grace_ends_at: '2027-01-30T21:00:00.000Z' } }))!.tone).toBe('warning')
    // Under review it asks nothing; what it cannot name it does not claim.
    expect(subscriptionStanding(at({ sub: { state: 'past_due', trial_ends_at: null, grace_ends_at: null }, underReview: true }))!.kind).toBe('review')
    expect(subscriptionStanding(at({ sub: { state: 'past_due', trial_ends_at: null, grace_ends_at: null }, invoices: [] }))).toMatchObject({ kind: 'past_due', bodyKey: 'bodyPlain', actions: [] })
  })
  it('invoices that could not be read are not "no invoices": the stop says who can pay, and offers a retry only when the read failed', () => {
    const stopped = { state: 'suspended', trial_ends_at: null }
    expect(subscriptionStanding(at({ sub: stopped, invoices: null }))).toMatchObject({ kind: 'stopped_unread', group: 'stoppedUnread', bodyKey: 'forbidden', actions: ['export'] })
    expect(subscriptionStanding(at({ sub: stopped, invoices: null, unreadReason: 'failed' }))).toMatchObject({ kind: 'stopped_unread', bodyKey: 'failed', actions: ['export', 'retry'] })
    expect(subscriptionStanding(at({ sub: stopped, invoices: [] }))!.kind).toBe('stopped_none')
  })
  it('a trial with no invoice promises nothing the trial end does not do', () => {
    const standing = subscriptionStanding(at({ sub: { state: 'trialing', trial_ends_at: '2027-01-14T21:00:00.000Z' }, invoices: [] }))!
    expect(standing).toMatchObject({ kind: 'trial', bodyKey: 'noInvoice' })
    for (const lang of ['ar', 'en'] as const) {
      const text: string = JSON.parse(readFileSync(resolve(import.meta.dirname, `../../../i18n/locales/${lang}/subscription.json`), 'utf8')).subscription.standing.trial.noInvoice
      expect(text, lang).not.toMatch(/read-only|للقراءة فقط/)
    }
  })
  it('after a rejected transfer the trial runs past its end: the invoice due day is the one named, with no past date to pay before', () => {
    const due = '2027-01-12T21:00:00.000Z'
    const standing = subscriptionStanding(at({ sub: { state: 'trialing', trial_ends_at: '2027-01-05T21:00:00.000Z' }, invoices: [invoice({ period_start: '2027-01-06', due_at: due })] }))!
    expect(standing).toMatchObject({ kind: 'trial_invoice', bodyKey: 'bodyAfterEnd', due })
    expect(subscriptionStanding(at({ sub: { state: 'trialing', trial_ends_at: '2027-01-14T21:00:00.000Z' }, invoices: [invoice()] }))!.bodyKey).toBe('body')
    // A trial past its end with nothing open does not claim it "ends" on a past day.
    expect(subscriptionStanding(at({ sub: { state: 'trialing', trial_ends_at: '2027-01-05T21:00:00.000Z' }, invoices: [] }))).toMatchObject({ kind: 'trial', titleKey: 'titlePastEnd', bodyKey: 'pastEnd' })
  })
  it('the used-period debt says "falls due" before its day and "fell due" after it', () => {
    const owe = (due: string) => subscriptionStanding(at({ sub: { state: 'active', trial_ends_at: null, used_period_unpaid: true }, invoices: [invoice({ due_at: due })] }))!
    expect(owe('2027-01-05T21:00:00.000Z').bodyKey).toBe('body')
    expect(owe('2027-01-20T21:00:00.000Z').bodyKey).toBe('bodyDue')
  })
})
