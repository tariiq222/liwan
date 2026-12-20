import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import * as card from '@liwan/commercial-ui/app/utils/paymentMethod'
import { loadSfc } from './sfc'

const noop = () => ''
const view = (paymentMethod: unknown, enabled = true) => ({ state: 'active', current_period: null, applied: null, target: null, pending_order: null, renewal_at: null, trial_ends_at: null, grace_ends_at: null, auto_renew: { enabled, consent_at: null, payment_method: paymentMethod } })
const savedCard = { id: 'pm-secret-id', brand: 'visa', last_four: '4242', exp_month: 3, exp_year: 2099, status: 'active', is_default: true }
const sfc = loadSfc('components/vendor/SubscriptionSummary.vue', {
  useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }),
  customerDisplayBadge: () => ({ tone: 'neutral', labelKey: 'badge' }), orderFulfillmentBadge: noop, orderPaymentBadge: noop,
  subscriptionDisplayState: () => 'active', targetStatus: () => 'none', cadenceLabel: noop, formatCommercialMoney: noop, sar: noop, formatBusinessDate: noop,
  ...card,
})

describe('SubscriptionSummary saved card', () => {
  it('shows brand, masked digits, expiry and status, never the card id', async () => {
    const html = await sfc.html({ subscription: view(savedCard) })
    expect(html).toContain('visa')
    expect(html).toContain('•••• 4242')
    expect(html).toContain('03/99')
    expect(html).not.toContain('pm-secret-id')
    expect(html).toContain('vendor.customers.sub.cardState.active')
  })
  it('reads an expired card as expired', async () => {
    expect(await sfc.html({ subscription: view({ ...savedCard, exp_year: 2020 }) })).toContain('vendor.customers.sub.cardState.expired')
  })
  it('says no card is saved when there is none', async () => {
    const html = await sfc.html({ subscription: view(null, false) })
    expect(html).toContain('vendor.customers.sub.cardNone')
    expect(html).not.toContain('vendor.customers.sub.cardExpiry')
  })
})

describe('SubscriptionSummary state and vendor suspension', () => {
  it('names the subscription\'s own state, and our suspension beside it when both are true', async () => {
    const stopped = { ...view(null), state: 'suspended', vendor_suspended: true }
    const html = await sfc.html({ subscription: stopped })
    expect(html).toContain('vendor.customers.sub.ownStates.suspended')
    expect(html).toContain('vendor.customers.sub.vendorSuspended')
    const own = sfc.setup({ subscription: stopped })
    // The own state is read as if we had not suspended, so the unpaid stop is not hidden by it.
    expect(own.ownDisplay.value).toBe('active')
  })
  it('shows no suspension badge when only the subscription is stopped or ended', async () => {
    for (const state of ['suspended', 'cancelled']) {
      const html = await sfc.html({ subscription: { ...view(null), state, vendor_suspended: false } })
      expect(html, state).toContain(`vendor.customers.sub.ownStates.${state}`)
      expect(html, state).not.toContain('vendor.customers.sub.vendorSuspended')
    }
  })
})

describe('SubscriptionSummary of an ended subscription', () => {
  it('says the day it ended, not a period or a renewal', async () => {
    const ended = await sfc.html({ subscription: { ...view(null), state: 'cancelled', renewal_at: '2027-04-01', current_period: { start: '2027-03-01', end: '2027-04-01' }, ended_on: '2027-03-10' } })
    expect(ended).toContain('vendor.customers.sub.endedOn')
    expect(ended).not.toContain('vendor.customers.sub.period'); expect(ended).not.toContain('vendor.customers.renewal')
    const running = await sfc.html({ subscription: view(null) })
    expect(running).not.toContain('vendor.customers.sub.endedOn'); expect(running).toContain('vendor.customers.renewal')
  })
})
