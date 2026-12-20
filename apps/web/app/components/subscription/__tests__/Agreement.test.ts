import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import * as humanizeId from '@liwan/ui/app/utils/humanizeId'
import * as contracts from '@liwan/commercial-contracts'
import * as subscriptionUtils from '../../../utils/subscription'

const component = resolve(__dirname, '../Agreement.vue')
const messages: Record<string, string> = {
  'subscription.apps.crm': 'CRM-name', 'subscription.apps.ai': 'AI-name',
  'subscription.agreement.starts': 'L-starts', 'subscription.agreement.startsOnRenewal': 'starts on renewal {date}', 'subscription.agreement.startsAfterPayment': 'starts after payment',
  'subscription.agreement.apps': 'L-apps', 'subscription.agreement.users': 'L-users', 'subscription.agreement.storage': 'L-storage', 'subscription.agreement.storageValue': '{gb} GB', 'subscription.agreement.branches': 'L-branches',
  'subscription.agreement.amount': 'L-amount', 'subscription.agreement.firstInvoiceTotal': 'L-total', 'subscription.agreement.dueNow': 'L-due', 'subscription.agreement.noApps': 'no-apps', 'subscription.agreement.setupFee': 'L-setup', 'subscription.agreement.term': 'L-term', 'subscription.agreement.termMonths': '{count} months', 'subscription.agreement.termUntil': 'until {date}',
  'subscription.summary.renewal': 'L-renewal', 'subscription.cadence.month': 'monthly', 'subscription.cadence.year': 'yearly',
}
const Row = Vue.defineComponent({ inheritAttrs: false, props: { label: String, value: [String, Number] }, setup: (props, { attrs, slots }) => () => Vue.h('div', { ...attrs, 'data-row': props.label }, [props.value ?? '', slots.default?.()]) })
const Badge = Vue.defineComponent({ inheritAttrs: false, props: { label: String }, setup: (props) => () => Vue.h('span', { 'data-badge': props.label }) })
const agreement = {
  id: '00000000-0000-4000-8000-000000000050', version: 1, status: 'active', issued_at: '2026-10-01T08:00:00.000Z', apps: ['crm', 'ai', 'projects_pro'], users: 12, storage_mb: 20480, extra_branches: 2,
  ai_allowance_units: null, trial_days: 0, cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 150000, setup_fee_minor: 50000, currency: 'SAR', exponent: 2, starts: 'now',
}
const render = (props: Record<string, unknown>, locale = 'en') => renderShared(component, { renewalAt: '2026-12-01', ...props }, {}, {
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
    expect(html).toContain('L-renewal'); expect(row(html, 'L-renewal')).toContain('2026')
    expect(html).not.toContain('L-starts'); expect(html).not.toContain('L-setup')
  })
  it('says an end date as a day, and leaves the renewal blank when there is none', async () => {
    const html = await render({ agreement: { ...agreement, term_months: null, end_date: '2027-06-30' }, renewalAt: null })
    expect(row(html, 'L-term')).toContain('until'); expect(row(html, 'L-term')).toContain('2027')
    expect(row(html, 'L-renewal')).toBe('')
  })
  it('an agreement waiting for the renewal day names that day, and has no renewal row of its own', async () => {
    const html = await render({ agreement: { ...agreement, status: 'issued', starts: 'renewal' }, waiting: true })
    expect(row(html, 'L-starts')).toContain('starts on renewal'); expect(row(html, 'L-starts')).toContain('2026')
    expect(html).not.toContain('L-renewal'); expect(html).not.toContain('L-setup')
  })
  it('a first deal waiting for payment says so and shows its setup fee; a change waiting for payment shows none', async () => {
    const first = await render({ agreement: { ...agreement, status: 'issued' }, waiting: true, firstDeal: true, renewalAt: null })
    expect(row(first, 'L-starts')).toBe('starts after payment'); expect(row(first, 'L-setup')).toContain('500.00')
    const change = await render({ agreement: { ...agreement, status: 'issued' }, waiting: true })
    expect(row(change, 'L-starts')).toBe('starts after payment'); expect(change).not.toContain('L-setup')
    expect(await render({ agreement: { ...agreement, status: 'issued', setup_fee_minor: 0 }, waiting: true, firstDeal: true })).not.toContain('L-setup')
  })
  it('a first deal shows the total of its first invoice, the cycle amount and the setup fee together', async () => {
    const html = await render({ agreement: { ...agreement, status: 'issued' }, waiting: true, firstDeal: true, renewalAt: null })
    expect(row(html, 'L-total')).toContain('2,000.00')
    expect(row(await render({ agreement: { ...agreement, status: 'issued', setup_fee_minor: 0 }, waiting: true, firstDeal: true }), 'L-total')).toContain('1,500.00')
    expect(await render({ agreement: { ...agreement, status: 'issued' }, waiting: true })).not.toContain('L-total')
    expect(await render({ agreement })).not.toContain('L-total')
  })
  it('a change shows what is due only when the order says so', async () => {
    const issued = { ...agreement, status: 'issued' }
    expect(row(await render({ agreement: issued, waiting: true, dueNow: { minor: 4000, currency: 'SAR', exponent: 2 } }), 'L-due')).toContain('40.00')
    expect(await render({ agreement: issued, waiting: true })).not.toContain('L-due')
    expect(await render({ agreement: issued, waiting: true, dueNow: null })).not.toContain('L-due')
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
