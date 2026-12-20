import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { CUSTOMER_AGREEMENT_FLOWS as FLOWS, customerAgreementFlow } from '@liwan/commercial-contracts/testing'
import * as cardPayment from '../../../utils/cardPayment'
import * as subscriptionUtils from '../../../utils/subscription'

const component = resolve(__dirname, '../AgreementCard.vue')
const NOW = Date.now(), DAY = 86_400_000
const ago = (days: number) => new Date(NOW - days * DAY).toISOString()
const messages: Record<string, string> = {
  'subscription.agreement.pay': 'PAY', 'subscription.agreement.firstInvoiceComes': 'first-invoice-comes', 'subscription.agreement.payBy': 'PAY-BY', 'subscription.agreement.viewInvoice': 'VIEW-INVOICE', 'subscription.agreement.viewUsage': 'VIEW-USAGE', 'subscription.summary.viewStatus': 'FOLLOW-STATUS',
  'subscription.agreement.turn.customerToday': 'T-customer-today', 'subscription.agreement.turn.vendorToday': 'T-vendor-today', 'subscription.agreement.turn.customer': 'T-customer-{count}', 'subscription.agreement.turn.vendor': 'T-vendor-{count}',
  'subscription.agreement.flow.pay.text': 'S-pay {date}', 'subscription.agreement.flow.pay.textActive': 'S-pay-active {date}', 'subscription.agreement.flow.review.text': 'S-review', 'subscription.agreement.flow.refunded.text': 'S-returned-first', 'subscription.agreement.flow.refunded.textChange': 'S-returned-change',
  'subscription.agreement.flow.ending.text': 'S-ending {date}', 'subscription.agreement.flow.ending.textActive': 'S-ending-active {date}', 'subscription.agreement.flow.scheduled.text': 'S-scheduled {date}', 'subscription.agreement.flow.preparing.text': 'S-paid', 'subscription.agreement.flow.preparing.textTrial': 'S-trial-starts', 'subscription.agreement.flow.preparing.textFree': 'S-preparing',
  'subscription.agreement.flow.above_usage.text': 'S-above {used}|{agreed}|{date}', 'subscription.agreement.flow.deferred.text': 'S-deferred', 'subscription.agreement.flow.deferred.textLimit': 'S-deferred-limit {used}|{agreed}',
  'subscription.agreement.limit.users': '{count} users', 'subscription.agreement.limit.storage': '{count} GB', 'subscription.agreement.limit.branches': '{count} branches', 'subscription.agreement.limit.other': '{count} ({label})',
  'subscription.usage.keys.projects_max_projects': 'Projects',
  'subscription.agreement.flow.setup_delayed.text': 'S-setup-late', 'subscription.agreement.flow.setup_delayed.textOn': 'S-setup-refund {date}',
}
const Rows = Vue.defineComponent({ inheritAttrs: false, props: { withoutAmounts: Boolean, waiting: Boolean, trial: Boolean }, setup: (props) => () => Vue.h('dl', { 'data-rows': 'true', 'data-without-amounts': String(props.withoutAmounts), 'data-waiting': String(props.waiting), 'data-trial': String(props.trial) }) })
const agreement = (flow: Record<string, unknown>, over: Record<string, unknown> = {}) => ({ id: '00000000-0000-4000-8000-000000000050', version: 1, status: 'active', trial_days: 0, flow, ...over })
const amount = { currency: 'SAR', exponent: 2, minor: 70000 }
const render = async (props: Record<string, unknown>) => (await renderShared(component, { canPay: true, ...props }, {}, {
  messages, stubs: { SubscriptionAgreement: Rows },
  modules: { '@/utils/cardPayment': cardPayment, '@/utils/subscription': subscriptionUtils },
  globals: { useI18n: () => ({ t: (key: string, params: Record<string, unknown> = {}) => (messages[key] ?? key).replace(/\{(\w+)\}/g, (_, name: string) => String(params[name] ?? '')), te: (key: string) => key in messages, locale: Vue.ref('en') }) },
})).replace(/[\u2066-\u2069]/g, '')
const has = (html: string, id: string) => html.includes(`data-testid="${id}"`)

describe('SubscriptionAgreementCard', () => {
  it('an agreement in force with an open renewal invoice carries the turn and the Pay button on its own card', async () => {
    const html = await render({ agreement: agreement(customerAgreementFlow({ turn: 'customer', next: 'pay', since: ago(3), on: '2031-02-08', amount, order_id: 'order-renewal', invoice_id: 'inv-renewal' })) })
    expect(html).toContain('S-pay-active'); expect(html).toContain('T-customer-3'); expect(html).toContain('href="/subscription/pay/order-renewal"'); expect(html).toContain('PAY')
    expect(html).toContain('data-waiting="false"')
  })
  it('a waiting agreement words its own sentence and says its date', async () => {
    const html = await render({ agreement: agreement(customerAgreementFlow({ turn: 'customer', next: 'pay', since: ago(0), on: '2031-02-08' })), waiting: true })
    expect(html).toContain('S-pay 08/02/2031'); expect(html).toContain('T-customer-today'); expect(html).not.toContain('S-pay-active')
  })
  it('says the turn in days with the plural count, today having its own words', async () => {
    for (const [days, text] of [[0, 'T-vendor-today'], [1, 'T-vendor-1'], [2, 'T-vendor-2'], [11, 'T-vendor-11']] as const)
      expect(await render({ agreement: agreement(customerAgreementFlow({ turn: 'vendor', next: 'wait', since: ago(days) })) }), String(days)).toContain(text)
  })
  it('a reader who may not pay sees whose turn it is and who pays, not a dead button', async () => {
    const html = await render({ agreement: agreement(FLOWS.pay), canPay: false })
    expect(has(html, 'agreement-flow-pay')).toBe(false); expect(has(html, 'agreement-flow-pay-by')).toBe(true); expect(html).toContain('T-customer-')
  })
  it('a transfer under review has no payment, and the invoice only for who may pay', async () => {
    const html = await render({ agreement: agreement(FLOWS.under_review) })
    expect(html).toContain('S-review'); expect(has(html, 'agreement-flow-pay')).toBe(false); expect(html).toContain('href="/subscription/invoices/inv-1"')
    expect(has(await render({ agreement: agreement(FLOWS.under_review), canPay: false }), 'agreement-flow-invoice')).toBe(false)
  })
  it('words what is being prepared by what it follows: a payment, a trial that starts without one, or neither', async () => {
    const free = customerAgreementFlow({ turn: 'vendor', next: 'wait', amount: { ...amount, minor: 0 }, invoice_id: null })
    const said = async (...props: Parameters<typeof agreement>) => /S-(paid|trial-starts|preparing)/.exec(await render({ agreement: agreement(...props), waiting: true, firstDeal: true }))?.[1]
    expect(await said(FLOWS.preparing)).toBe('paid'); expect(await said(FLOWS.preparing, { trial_days: 14 })).toBe('paid')
    expect(await said(free, { trial_days: 14 })).toBe('trial-starts'); expect(await said(free)).toBe('preparing')
    // A change during a running trial is no start of one.
    expect(await render({ agreement: agreement(free, { trial_days: 14 }), waiting: true })).toContain('S-preparing')
  })
  it('says the payment was returned, never that it arrived, and that a running customer keeps its agreement', async () => {
    const first = await render({ agreement: agreement(FLOWS.refunded), waiting: true, firstDeal: true }), change = await render({ agreement: agreement(FLOWS.refunded), waiting: true })
    expect(first).toContain('S-returned-first'); expect(change).toContain('S-returned-change')
    for (const html of [first, change]) { expect(html).not.toMatch(/S-(paid|trial-starts|preparing)/); expect(has(html, 'agreement-flow-pay')).toBe(false) }
  })
  it('a late setup says the payment is safe, and the day the money goes back once the server gives it', async () => {
    const late = await render({ agreement: agreement(FLOWS.setup_delayed), waiting: true, firstDeal: true })
    expect(late).toContain('S-setup-late'); expect(has(late, 'agreement-flow-pay')).toBe(false)
    expect(await render({ agreement: agreement(FLOWS.setup_refund_day), waiting: true, firstDeal: true })).toContain('S-setup-refund 08/01/2031')
  })
  it('an ending subscription says its last day and has no turn and no action', async () => {
    const html = await render({ agreement: agreement(FLOWS.ending) })
    expect(html).toContain('S-ending-active'); expect(has(html, 'agreement-flow-next')).toBe(false)
    expect(await render({ agreement: agreement(FLOWS.ending), waiting: true })).toContain('S-ending 01/02/2031')
  })
  it('above usage the warning names the counts and the date, the usage is the one action, and no amount of the waiting agreement shows', async () => {
    const html = await render({ agreement: agreement(FLOWS.above_usage), waiting: true })
    expect(has(html, 'agreement-flow-warning')).toBe(true); expect(html).toContain('S-above 12 users|5 users|01/02/2031')
    expect(html).toContain('data-without-amounts="true"'); expect(html).toContain('href="#storage-usage"'); expect(has(html, 'agreement-flow-pay')).toBe(false)
    expect(await render({ agreement: agreement(FLOWS.scheduled), waiting: true })).toContain('data-without-amounts="false"')
  })
  it('reads a limit as users, gigabytes or branches, and any other by its usage label', async () => {
    const limit = (key: string, used: number, agreed: number) => agreement(customerAgreementFlow({ turn: 'customer', next: 'fit_usage', reason: 'above_usage', on: '2031-02-01', limit: { key, used, agreed, observed_at: ago(0) } }))
    expect(await render({ agreement: limit('storage.limit_mb', 15360, 10240), waiting: true })).toContain('S-above 15 GB|10 GB')
    expect(await render({ agreement: limit('branches.extra_limit', 3, 1), waiting: true })).toContain('S-above 3 branches|1 branches')
    expect(await render({ agreement: limit('projects.max_projects', 9, 5), waiting: true })).toContain('S-above 9 (Projects)|5 (Projects)')
  })
  it('a deferred change names the counts when the flow carries them, and not otherwise', async () => {
    expect(await render({ agreement: agreement(FLOWS.deferred), waiting: true })).toContain('S-deferred-limit 12 users|5 users')
    expect(await render({ agreement: agreement(customerAgreementFlow({ turn: 'customer', next: 'fit_usage', reason: 'deferred' })), waiting: true })).toContain('S-deferred')
  })
  it('says nothing for a flow with nothing to say, and offers the order status when it is given', async () => {
    const quiet = await render({ agreement: agreement(FLOWS.active) })
    expect(has(quiet, 'agreement-flow-text')).toBe(false); expect(has(quiet, 'agreement-flow-next')).toBe(false)
    expect(await render({ agreement: agreement(FLOWS.preparing), waiting: true, statusOrderId: 'order-9' })).toContain('FOLLOW-STATUS')
  })
  it('names the trial end as the date, and says when the first invoice comes only while the server gives no total', async () => {
    const trial = await render({ agreement: agreement(FLOWS.active), trial: true })
    expect(trial).toContain('data-trial="true"'); expect(has(trial, 'agreement-flow-first-invoice')).toBe(true)
    expect(has(await render({ agreement: agreement(FLOWS.pay), trial: true }), 'agreement-flow-first-invoice')).toBe(false)
    expect(has(await render({ agreement: agreement(FLOWS.active) }), 'agreement-flow-first-invoice')).toBe(false)
  })
})
