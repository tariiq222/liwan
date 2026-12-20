import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import * as humanizeId from '@liwan/ui/app/utils/humanizeId'
import { CUSTOMER_AGREEMENT_FLOWS as FLOWS, customerAgreementFlow } from '@liwan/commercial-contracts/testing'
import * as contracts from '@liwan/commercial-contracts'
import * as subscriptionUtils from '../../../utils/subscription'

const component = resolve(__dirname, '../Agreement.vue')
const messages: Record<string, string> = {
  'subscription.apps.crm': 'CRM-name', 'subscription.apps.ai': 'AI-name',
  'subscription.agreement.starts': 'L-starts', 'subscription.agreement.startsOnRenewal': 'starts on renewal {date}', 'subscription.agreement.startsAfterPayment': 'after payment', 'subscription.agreement.dueDay': 'L-due-day', 'subscription.agreement.endDay': 'L-end-day',
  'subscription.agreement.apps': 'L-apps', 'subscription.agreement.users': 'L-users', 'subscription.agreement.storage': 'L-storage', 'subscription.agreement.storageValue': '{gb} GB', 'subscription.agreement.branches': 'L-branches',
  'subscription.agreement.amount': 'L-amount', 'subscription.agreement.firstInvoiceTotal': 'L-total', 'subscription.agreement.dueNow': 'L-due', 'subscription.agreement.openInvoice': 'L-open', 'subscription.agreement.returnedAmount': 'L-returned', 'subscription.agreement.noApps': 'no-apps', 'subscription.agreement.setupFee': 'L-setup', 'subscription.agreement.term': 'L-term', 'subscription.agreement.termMonths': '{count} months', 'subscription.agreement.termUntil': 'until {date}',
  'subscription.summary.renewal': 'L-renewal', 'subscription.agreement.trialEnds': 'L-trial-ends', 'subscription.cadence.month': 'monthly', 'subscription.cadence.year': 'yearly',
}
const Row = Vue.defineComponent({ inheritAttrs: false, props: { label: String, value: [String, Number] }, setup: (props, { attrs, slots }) => () => Vue.h('div', { ...attrs, 'data-row': props.label }, [props.value ?? '', slots.default?.()]) })
const Badge = Vue.defineComponent({ inheritAttrs: false, props: { label: String }, setup: (props) => () => Vue.h('span', { 'data-badge': props.label }) })
const agreement = {
  id: '00000000-0000-4000-8000-000000000050', version: 1, status: 'active', issued_at: '2026-10-01T08:00:00.000Z', apps: ['crm', 'ai', 'projects_pro'], users: 12, storage_mb: 20480, extra_branches: 2,
  ai_allowance_units: null, trial_days: 0, cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 150000, setup_fee_minor: 50000, currency: 'SAR', exponent: 2, starts: 'now', flow: FLOWS.active,
}
const render = (props: Record<string, unknown>, locale = 'en') => renderShared(component, { ...props }, {}, {
  messages, stubs: { SharedPropertyRow: Row, SharedStatusBadge: Badge },
  modules: { '@liwan/commercial-contracts': contracts, '@/utils/subscription': subscriptionUtils, '@liwan/ui/app/utils/formatDate': formatDate, '@liwan/ui/app/utils/humanizeId': humanizeId },
  globals: { useI18n: () => ({ t: (key: string, params: Record<string, unknown> = {}) => (messages[key] ?? key).replace(/\{(\w+)\}/g, (_, name: string) => String(params[name] ?? '')), te: (key: string) => key in messages, locale: Vue.ref(locale) }) },
})
const row = (html: string, label: string) => new RegExp(`data-row="${label}"[^>]*>(.*?)</div>`).exec(html)?.[1]?.replace(/<!--.*?-->/g, '').replace(/<[^>]+>/g, '').replace(/[\u2066-\u2069]/g, '') ?? null

describe('SubscriptionAgreement', () => {
  it('shows what was agreed: applications by name, the capacity, the amount with its cycle, the term and the next renewal', async () => {
    const html = await render({ agreement })
    expect(html).toContain('data-badge="CRM-name"'); expect(html).toContain('data-badge="AI-name"')
    // An application with no translation reads as words, never as its raw id.
    expect(html).toContain('data-badge="Projects pro"'); expect(html).not.toContain('projects_pro')
    expect(row(html, 'L-users')).toBe('12'); expect(row(html, 'L-storage')).toBe('20 GB'); expect(row(html, 'L-branches')).toBe('2')
    expect(row(html, 'L-amount')).toContain('1,500.00'); expect(row(html, 'L-amount')).toContain('monthly')
    expect(row(html, 'L-term')).toBe('12 months')
    expect(html).toContain('L-renewal'); expect(row(html, 'L-renewal')).toContain('2031')
    expect(html).not.toContain('L-starts'); expect(html).not.toContain('L-setup')
  })
  it('says an end date as a day, and has no renewal row when there is no day', async () => {
    const html = await render({ agreement: { ...agreement, term_months: null, end_date: '2027-06-30', flow: customerAgreementFlow() } })
    expect(row(html, 'L-term')).toContain('until'); expect(row(html, 'L-term')).toContain('2027')
    expect(html).not.toContain('L-renewal')
  })
  it('an agreement waiting for the renewal day names that day, and has no renewal row of its own', async () => {
    const html = await render({ agreement: { ...agreement, status: 'issued', starts: 'renewal', flow: FLOWS.scheduled }, waiting: true })
    expect(row(html, 'L-starts')).toContain('starts on renewal'); expect(row(html, 'L-starts')).toContain('2031')
    expect(html).not.toContain('L-renewal'); expect(html).not.toContain('L-setup')
  })
  it('an agreement waiting for its payment starts after it, which names no day; the due day has its own name, and only a first deal its setup fee', async () => {
    const pay = { ...agreement, status: 'issued', flow: FLOWS.pay }
    const first = await render({ agreement: pay, waiting: true, firstDeal: true }), change = await render({ agreement: pay, waiting: true })
    for (const html of [first, change]) {
      expect(row(html, 'L-starts')).toBe('after payment'); expect(row(html, 'L-due-day')).toBe('08/01/2031'); expect(html).not.toContain('L-renewal')
    }
    expect(row(first, 'L-setup')).toContain('500.00'); expect(change).not.toContain('L-setup')
    const reviewed = await render({ agreement: { ...pay, flow: FLOWS.under_review }, waiting: true })
    expect(row(reviewed, 'L-starts')).toBe('after payment'); expect(reviewed).not.toContain('L-due-day')
    expect(await render({ agreement: { ...pay, flow: FLOWS.preparing }, waiting: true })).not.toContain('L-starts')
    // Money that went back starts nothing, whatever day the agreement named.
    expect(await render({ agreement: { ...pay, starts: 'renewal', flow: { ...FLOWS.refunded, on: '2031-02-01' } }, waiting: true })).not.toContain('L-starts')
    expect(await render({ agreement: { ...agreement, status: 'issued', setup_fee_minor: 0 }, waiting: true, firstDeal: true })).not.toContain('L-setup')
  })
  it('names the amount of the invoice or order its turn is about, as the server stored it: the first invoice of a first deal, what a change owes, the open invoice of an agreement in force', async () => {
    const amount = { currency: 'SAR', exponent: 2, minor: 345000 }
    const flow = customerAgreementFlow({ turn: 'customer', next: 'pay', on: '2031-02-08', amount })
    // The total is the flow's: it is not the cycle amount plus the setup fee (2,000.00 here).
    expect(row(await render({ agreement: { ...agreement, status: 'issued', flow }, waiting: true, firstDeal: true }), 'L-total')).toContain('3,450.00')
    expect(row(await render({ agreement: { ...agreement, status: 'issued', flow }, waiting: true }), 'L-due')).toContain('3,450.00')
    expect(row(await render({ agreement: { ...agreement, flow } }), 'L-open')).toContain('3,450.00')
    // Returned money is neither an invoice to come nor due.
    for (const firstDeal of [true, false]) {
      const html = await render({ agreement: { ...agreement, status: 'issued', flow: FLOWS.refunded }, waiting: true, firstDeal })
      expect(row(html, 'L-returned')).toContain('700.00'); expect(html).not.toContain('L-total'); expect(html).not.toContain('L-due')
    }
  })
  it('shows no invoice amount while the flow gives none', async () => {
    // A trial that starts without a payment asks zero, which is not the total of the first invoice still to come.
    const free = customerAgreementFlow({ turn: 'vendor', next: 'wait', amount: { currency: 'SAR', exponent: 2, minor: 0 }, invoice_id: null })
    expect(await render({ agreement: { ...agreement, status: 'issued', trial_days: 14, flow: free }, waiting: true, firstDeal: true })).not.toContain('L-total')
    for (const props of [{ waiting: true, firstDeal: true }, { waiting: true }, {}]) {
      const html = await render({ agreement: { ...agreement, status: 'issued', setup_fee_minor: 50000, flow: FLOWS.active }, ...props })
      for (const label of ['L-total', 'L-due', 'L-open']) expect(html, label).not.toContain(label)
    }
  })
  it('leaves every amount out when asked: above usage only the amount in force is named', async () => {
    const html = await render({ agreement: { ...agreement, status: 'issued', flow: customerAgreementFlow({ ...FLOWS.above_usage, order_id: 'order-1', amount: { currency: 'SAR', exponent: 2, minor: 345000 } }) }, waiting: true, firstDeal: true, withoutAmounts: true })
    for (const label of ['L-amount', 'L-setup', 'L-total', 'L-due']) expect(html, label).not.toContain(label)
    expect(row(html, 'L-users')).toBe('12'); expect(row(html, 'L-starts')).toContain('2031')
  })
  it('shows each day of an agreement in force under its own name alone: the renewal, the end of the trial, the day to pay by, the last day', async () => {
    const LABELS = ['L-renewal', 'L-trial-ends', 'L-due-day', 'L-end-day']
    for (const [flow, trial, label, day] of [
      [FLOWS.active, false, 'L-renewal', '01/02/2031'], [FLOWS.active, true, 'L-trial-ends', '01/02/2031'], [FLOWS.pay, false, 'L-due-day', '08/01/2031'], [FLOWS.pay, true, 'L-due-day', '08/01/2031'],
      [FLOWS.ending, false, 'L-end-day', '01/02/2031'], [FLOWS.ending, true, 'L-end-day', '01/02/2031'],
    ] as const) {
      const html = await render({ agreement: { ...agreement, flow }, trial })
      expect(LABELS.filter(l => html.includes(l)), label).toEqual([label]); expect(row(html, label)).toBe(day)
    }
    const waiting = await render({ agreement: { ...agreement, status: 'issued', starts: 'renewal', flow: FLOWS.ending }, waiting: true })
    expect(row(waiting, 'L-end-day')).toBe('01/02/2031'); expect(waiting).not.toContain('L-starts')
  })
  it('shows a converted agreement as it is: no applications, storage that is not whole gigabytes', async () => {
    const html = await render({ agreement: { ...agreement, apps: [], storage_mb: 1536 } })
    expect(html).toContain('data-testid="agreement-no-apps"'); expect(html).not.toContain('data-testid="agreement-apps"')
    expect(row(html, 'L-storage')).toBe('1.5 GB')
  })
  it('prints amounts in the agreement currency and Latin digits in Arabic', async () => {
    const html = await render({ agreement: { ...agreement, currency: 'SAR' } }, 'ar')
    expect(row(html, 'L-amount')).toContain('1,500.00')
  })
})
