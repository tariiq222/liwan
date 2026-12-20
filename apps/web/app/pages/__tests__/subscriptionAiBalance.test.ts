import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import * as subscriptionUtils from '../../utils/subscription'
import { loadPageScript } from './helpers/pageScript'

const PAGE = 'app/pages/subscription/ai-balance.vue'
const CATALOG = { currency: 'SAR', exponent: 2, amounts_minor: [5000, 10000, 25000], minimum_minor: 5000, usd_rate: '3.75' }

/** One browser session against a server that places one order for each key, moves the revision with it, and can lose or refuse its answers. */
function session(options: { lostAnswers?: number; refuse?: string; amounts?: number[] } = {}) {
  const keys = new Map<string, string>()
  const store = { getItem: (name: string) => keys.get(name) ?? null, setItem: (name: string, value: string) => { keys.set(name, value) }, removeItem: (name: string) => { keys.delete(name) } }
  const calls: Array<{ key: string; amount_minor: number; expected_subscription_revision: number }> = [], orders = new Map<string, { id: string }>()
  let revision = 4, lost = options.lostAnswers ?? 0
  const api = {
    subscription: async () => ({ revision }), aiTopupCatalog: async () => ({ ...CATALOG, amounts_minor: options.amounts ?? CATALOG.amounts_minor }),
    orderAiTopup: async (action: string, body: { amount_minor: number; expected_subscription_revision: number }) => {
      const key = subscriptionUtils.idempotencyKey(store, action); calls.push({ key, ...body })
      if (options.refuse) throw { data: { data: { code: options.refuse } } }
      const placed = orders.get(key)
      if (placed) return { order: placed, replay: true }
      const order = { id: `order-${orders.size + 1}` }; orders.set(key, order); revision += 1
      if (lost-- > 0) throw new Error('the answer was lost')
      return { order, replay: false }
    },
    done: (action: string) => subscriptionUtils.forgetIdempotencyKey(store, action),
  }
  return { api, calls, orders, navigateTo: vi.fn(), changedElsewhere: () => { revision += 2 } }
}
const load = (browser: ReturnType<typeof session>, user = { manage: true, read: true, rootCompany: true }) => loadPageScript(PAGE, {
  ...subscriptionUtils, payPath: (id: string) => `/subscription/pay/${id}`, navigateTo: browser.navigateTo,
  useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }), useSubscriptionApi: () => browser.api, useHydrated: () => Vue.ref(true),
  useCustomerCapabilities: () => ({ can: (capability: string) => (capability === 'subscription.manage' ? user.manage : user.read), rootCompany: Vue.ref(user.rootCompany) }),
  useAsyncData: async (_key: string, read: () => Promise<unknown>, options: { immediate?: boolean } = {}) => ({ data: Vue.ref(options.immediate === false ? null : await read()), error: Vue.ref(null), pending: Vue.ref(false), refresh: async () => {} }),
})
const choose = (state: Awaited<ReturnType<typeof load>>, minor: number) => { state.chosenValue.value = String(minor); state.confirming.value = true }

describe('the AI balance page', () => {
  it('offers the amounts the control plane lists, in its currency, and orders nothing before the amount is confirmed', async () => {
    const browser = session(), state = await load(browser)
    expect(state.options.value.map((option: { value: string }) => option.value)).toEqual(['5000', '10000', '25000'])
    expect(state.options.value[1].label).toContain('100.00')
    state.chosenValue.value = '10000'
    expect(state.chosen.value).toBe(10000); expect(state.confirming.value).toBe(false)
    expect(state.money(10000)).toContain('100.00')
    expect(browser.calls).toEqual([]); expect(browser.navigateTo).not.toHaveBeenCalled()
    // Another amount takes the confirmation back: what was shown is never what is paid.
    state.confirming.value = true; state.chosenValue.value = '25000'
    expect(state.confirming.value).toBe(false)
  })
  it('places the order on the confirmed amount and the revision it read, then opens the payment', async () => {
    const browser = session(), state = await load(browser)
    choose(state, 10000)
    await state.order()
    expect(browser.calls).toEqual([{ key: browser.calls[0]!.key, amount_minor: 10000, expected_subscription_revision: 4 }])
    expect(browser.navigateTo).toHaveBeenCalledExactlyOnceWith('/subscription/pay/order-1')
    expect(state.failure.value).toBeNull()
  })
  it('sent again after its answer was lost, replays the first order instead of placing a second', async () => {
    const browser = session({ lostAnswers: 1 }), state = await load(browser)
    choose(state, 5000)
    await state.order()
    expect(state.failure.value).toBeTruthy(); expect(browser.navigateTo).not.toHaveBeenCalled()
    await state.order()
    expect(browser.calls.map(call => [call.key, call.expected_subscription_revision])).toEqual([[browser.calls[0]!.key, 4], [browser.calls[0]!.key, 5]])
    expect(browser.orders.size).toBe(1); expect(state.failure.value).toBeNull()
    expect(browser.navigateTo).toHaveBeenCalledExactlyOnceWith('/subscription/pay/order-1')
  })
  it('buying the same amount again from a later page is a new order, not the older one', async () => {
    const browser = session()
    for (let visit = 0; visit < 2; visit++) {
      const state = await load(browser)
      choose(state, 10000)
      await state.order()
    }
    expect(browser.orders.size).toBe(2)
    expect(browser.calls[1]!.key).not.toBe(browser.calls[0]!.key)
    expect(browser.navigateTo).toHaveBeenLastCalledWith('/subscription/pay/order-2')
  })
  it.each([
    ['ai_topup_amount_not_offered', 'subscription.topup.refusals.ai_topup_amount_not_offered'], ['ai_balance_limit_exceeded', 'subscription.topup.refusals.ai_balance_limit_exceeded'],
    ['currency_mismatch', 'subscription.topup.refusals.currency_mismatch'], ['revision_conflict', 'subscription.change.revisionConflict'], ['subscription_suspended', 'subscription.cancel.refusals.subscription_suspended'],
    ['invalid_billing_period', 'subscription.change.periodEnded'], ['root_company_required', 'subscription.change.rootCompanyRequired'], ['something_new', 'subscription.topup.refusals.failed'],
  ])('says the refusal %s in words and orders nothing', async (code, key) => {
    const browser = session({ refuse: code }), state = await load(browser)
    choose(state, 10000)
    await state.order()
    expect(state.failureMessage.value).toBe(key); expect(browser.orders.size).toBe(0); expect(browser.navigateTo).not.toHaveBeenCalled()
  })
  it('drops the key a refused decision used, so the next try is a new purchase', async () => {
    const browser = session({ refuse: 'idempotency_conflict' }), state = await load(browser)
    choose(state, 10000)
    await state.order(); await state.order()
    expect(browser.calls[1]!.key).not.toBe(browser.calls[0]!.key)
  })
  it('shows nothing to order when no amount is offered', async () => {
    const state = await load(session({ amounts: [] }))
    expect(state.options.value).toEqual([])
  })
  it.each([
    ['a branch company manager', { manage: false, read: true, rootCompany: false }, true],
    ['a root company reader who does not manage the subscription', { manage: false, read: true, rootCompany: true }, false],
  ])('%s: sends nothing and the page says why', async (_name, user, rootRequired) => {
    const browser = session(), state = await load(browser, user)
    expect(state.allowed.value).toBe(false); expect(state.rootRequired.value).toBe(rootRequired)
    expect(state.data.value).toBeNull()
    state.chosen.value = 10000; await state.order()
    expect(browser.calls).toEqual([])
  })
})
