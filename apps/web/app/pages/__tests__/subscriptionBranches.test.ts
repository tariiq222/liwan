import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import * as subscriptionUtils from '../../utils/subscription'
import { aiTopupAction, aiTopupRefusalKey, branchChangeAction, branchRefusalKey, branchRoom } from '../../utils/subscription'

const root = resolve(import.meta.dirname, '../../..')
const read = (p: string) => readFileSync(resolve(root, p), 'utf8')
const locale = (name: 'ar' | 'en') => JSON.parse(read(`i18n/locales/${name}/subscription.json`)).subscription

// A tenant manages alone the branches its configuration covers, with no price and no payment; anything that would change what it pays is asked of sales.
describe('the room of the places an agreement gives', () => {
  const summary = (places: number, places_used: number) => ({ places, places_used })
  it('is what is left of the places, never below zero', () => {
    expect(branchRoom(summary(5, 0))).toBe(5)
    expect(branchRoom(summary(5, 4))).toBe(1)
    expect(branchRoom(summary(5, 5))).toBe(0)
    expect(branchRoom(summary(2, 3))).toBe(0)
    expect(branchRoom(summary(0, 0))).toBe(0)
  })
})

describe('the subscription branches pages', () => {
  const list = read('app/pages/subscription/branches.vue'), row = read('app/components/subscription/BranchSummary.vue'), created = read('app/pages/subscription/branches/new.vue')
  it('offers the add while there is room, and the request to sales when there is none', () => {
    expect(list).toContain('v-if="canManageBranches && room > 0" to="/subscription/branches/new"')
    expect(list).toContain('v-else-if="canRequest" :to="requestTo"')
    expect(row).toContain("t('subscription.branches.room'")
    expect(created).toContain('room === 0'); expect(created).toContain('names.length < room')
  })
  it('places the change in one call, and shows no price, no breakdown and no payment step', () => {
    for (const source of [list, row, created]) expect(source).not.toMatch(/PriceBreakdown|QUOTE_IS_EXPIRED|payPath|startCardPayment|due_now|quote|accept\(/i)
    expect(list).toContain('api.changeBranches(action'); expect(created).toContain('api.changeBranches(action')
    // The key follows the change, is kept until the call succeeds, and a key met by another body is dropped.
    for (const source of [list, created]) { expect(source).toContain('api.done(action)'); expect(source).toContain("'idempotency_conflict'") }
    expect(list).toContain("path: '/subscription/status'"); expect(created).toContain("path: '/subscription/status'")
  })
  it('archives freely, restores only into a free place, and asks sales for a restore with none', () => {
    expect(row).toContain("v-if=\"actions && b.state === 'active'\" color=\"error\""); expect(row).not.toContain('branch-archive-request')
    expect(row).toContain('v-if="canRestore"'); expect(row).toContain('data-testid="branch-restore-request"')
    expect(row).toContain("changeRequestTo({ topic: 'branches' })")
  })
  it('names the places, never a free or a paid branch', () => {
    expect(row).toContain("t('subscription.branches.room'"); expect(row).not.toMatch(/billing|freeUsed|subscription\.branches\.paid/)
    for (const name of ['ar', 'en'] as const) for (const key of ['billing', 'freeUsed', 'paid']) expect(locale(name).branches[key], `${name}.${key}`).toBeUndefined()
    expect(locale('ar').branches.room).toContain('في اتفاقك')
  })
  it('names the refusal that sends the customer to sales, in both languages', () => {
    // A change still open is waited out, not finished or cancelled by the tenant: it has its own sentence on the list page and the add panel.
    expect(list).toContain('branchRefusalKey(failed.value)'); expect(created).toContain('branchRefusalKey(failureCode.value)')
    expect(branchRefusalKey('subscription_change_pending')).toBe('subscription.branches.refusals.subscription_change_pending')
    expect(branchRefusalKey('branch_name_taken')).toBe('subscription.branches.refusals.branch_name_taken')
    expect(branchRefusalKey('anything_else')).toBe('subscription.branches.refusals.failed')
    for (const name of ['ar', 'en'] as const) expect(locale(name).branches.refusals.subscription_change_pending, name).toBeTruthy()
    expect(list).toContain("'self_change_disabled'"); expect(created).toContain("'self_change_disabled'")
    for (const name of ['ar', 'en'] as const) {
      const strings = locale(name).branches
      for (const key of ['failed', 'branch_name_taken', 'branch_not_archived', 'branch_not_found', 'self_change_disabled', 'mixed_branch_change_unsupported', 'subscription_change_pending']) expect(strings.refusals[key], `${name}.${key}`).toBeTruthy()
      expect(strings.refusals.branch_limit_exceeded, `${name}.branch_limit_exceeded`).toBeUndefined()
      for (const key of ['open', 'title', 'action', 'description']) expect(strings.archive[key], `${name}.archive.${key}`).toBeTruthy()
      for (const key of ['open', 'ask', 'title', 'action', 'description']) expect(strings.restore[key], `${name}.restore.${key}`).toBeTruthy()
      for (const key of ['room', 'full', 'add', 'create', 'request']) expect(strings[key], `${name}.${key}`).toBeTruthy()
      // The pages the tenant acts on say nothing about prices or payment (only the refusal explains why sales must do it).
      expect(JSON.stringify([strings.room, strings.full, strings.add, strings.create, strings.archive, strings.restore, strings.newTitle, strings.newDescription])).not.toMatch(/price|pay|سعر|دفع/i)
    }
  })
})

// Every refusal of the direct routes is said in words, in both languages (contract F1: branches and AI top-ups).
const BRANCH_CODES = ['self_change_disabled', 'mixed_branch_change_unsupported', 'branch_not_found', 'branch_not_archived', 'branch_name_taken', 'revision_conflict', 'idempotency_conflict', 'subscription_required', 'subscription_change_pending', 'subscription_cancelling', 'subscription_suspended', 'subscription_cancelled', 'trial_ending', 'tenant_required', 'tenant_retiring', 'invalid_billing_period', 'usage_unavailable', 'downgrade_below_usage']
const TOPUP_CODES = ['ai_topup_amount_not_offered', 'ai_balance_limit_exceeded', 'currency_mismatch', 'revision_conflict', 'idempotency_conflict', 'subscription_required', 'subscription_change_pending', 'subscription_cancelling', 'subscription_suspended', 'subscription_cancelled', 'trial_ending', 'tenant_required', 'tenant_retiring', 'invalid_billing_period']
const worded = (name: 'ar' | 'en', key: string) => key.replace(/^subscription\./, '').split('.').reduce<any>((node, part) => node?.[part], locale(name))
describe('the refusals of the direct routes', () => {
  it('word every refusal of a branch change, in Arabic and English, never the generic sentence for a named code', () => {
    for (const code of BRANCH_CODES) {
      const key = branchRefusalKey(code)
      expect(key, code).not.toBe('subscription.branches.refusals.failed')
      for (const name of ['ar', 'en'] as const) expect(worded(name, key), `${name} ${code}`).toBeTruthy()
    }
  })
  it('word every refusal of an AI top-up, in Arabic and English, never the generic sentence for a named code', () => {
    for (const code of TOPUP_CODES) {
      const key = aiTopupRefusalKey(code)
      expect(key, code).not.toBe('subscription.topup.refusals.failed')
      for (const name of ['ar', 'en'] as const) expect(worded(name, key), `${name} ${code}`).toBeTruthy()
    }
    expect(aiTopupRefusalKey('anything_else')).toBe('subscription.topup.refusals.failed')
    for (const name of ['ar', 'en'] as const) expect(worded(name, 'subscription.topup.refusals.failed'), name).toBeTruthy()
  })
  it('keeps one key per change and per amount, and takes a new one when the branch, the names or the amount change', () => {
    expect(branchChangeAction('archive', 'b-1', 4)).toBe(branchChangeAction('archive', 'b-1', 4))
    expect(branchChangeAction('archive', 'b-1', 5)).not.toBe(branchChangeAction('archive', 'b-1', 4))
    expect(branchChangeAction('archive', 'b-2', 4)).not.toBe(branchChangeAction('archive', 'b-1', 4))
    expect(branchChangeAction('restore', 'b-1', 4)).not.toBe(branchChangeAction('archive', 'b-1', 4))
    expect(branchChangeAction('add', 'مكة|جدة', 4)).not.toBe(branchChangeAction('add', 'مكة', 4))
    expect(aiTopupAction(5000)).toBe(aiTopupAction(5000))
    expect(aiTopupAction(10000)).not.toBe(aiTopupAction(5000))
  })
})

/** One browser session against a server that places one order for each key, moves the revision with it, and can lose its answers. */
function session(options: { places: number; used: number; lostAnswers: number }) {
  const keys = new Map<string, string>()
  const store = { getItem: (name: string) => keys.get(name) ?? null, setItem: (name: string, value: string) => { keys.set(name, value) }, removeItem: (name: string) => { keys.delete(name) } }
  const calls: Array<{ key: string; expected_subscription_revision: number } & Record<string, unknown>> = [], orders = new Map<string, { id: string }>()
  let revision = 4, lost = options.lostAnswers
  const api = {
    subscription: async () => ({ revision }), branches: async () => ({ places: options.places, places_used: options.used }),
    changeBranches: async (action: string, body: { expected_subscription_revision: number }) => {
      const key = subscriptionUtils.idempotencyKey(store, action); calls.push({ key, ...body })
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
/** A page's own script, loaded in that session. */
async function load(file: string, { api, navigateTo }: ReturnType<typeof session>, user = { canManageBranches: true, rootCompany: true }) {
  const filename = resolve(root, file)
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'branch-page' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const bindings = {
    ...subscriptionUtils, _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}], ref: Vue.ref, computed: Vue.computed, definePageMeta: () => {}, navigateTo,
    useI18n: () => ({ t: (key: string) => key }), useSubscriptionApi: () => api, useHydrated: () => Vue.ref(true),
    useCustomerCapabilities: () => ({ can: () => true, canRequest: Vue.ref(true), rootCompany: Vue.ref(user.rootCompany), canManageBranches: Vue.ref(user.canManageBranches) }),
    useAsyncData: async (_key: string, read: () => Promise<unknown>) => ({ data: Vue.ref(await read()), error: Vue.ref(null), pending: Vue.ref(false), refresh: async () => {} }),
  }
  const code = ts.transpileModule(script, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  return await new Function(...Object.keys(bindings), code)(...Object.values(bindings)).setup({}, { expose: () => {} })
}
const LIST_PAGE = 'app/pages/subscription/branches.vue', ADD_PAGE = 'app/pages/subscription/branches/new.vue'
describe('the branch pages without the right to change branches', () => {
  it.each([['a manager of a branch company', false], ['a root company user who does not manage the subscription', true]])('%s: no change is sent, and the add page says why', async (_name, rootCompany) => {
    const browser = session({ places: 2, used: 1, lostAnswers: 0 }), user = { canManageBranches: false, rootCompany }
    const add = await load(ADD_PAGE, browser, user), list = await load(LIST_PAGE, browser, user)
    expect(add.allowed.value).toBe(false); expect(add.rootRequired.value).toBe(!rootCompany); expect(list.canManageBranches.value).toBe(false)
    add.names.value = ['Jeddah']; await add.create()
    for (const kind of ['archive', 'restore']) { list.changing.value = { kind, branch: { id: 'b-1', name: 'Jeddah' } }; await list.apply() }
    expect(browser.calls).toEqual([])
  })
})
describe('a branch change sent again after its answer was lost', () => {
  it('adds the last place once: the same key and names on the newer revision answer with the first order', async () => {
    const browser = session({ places: 1, used: 0, lostAnswers: 1 }), { calls, orders, navigateTo } = browser
    const state = await load(ADD_PAGE, browser)
    state.names.value = ['Jeddah']
    await state.create()
    expect(state.failure.value).toBeTruthy(); expect(navigateTo).not.toHaveBeenCalled()
    await state.create()
    expect(calls).toEqual([{ key: calls[0]!.key, expected_subscription_revision: 4, add: [{ name: 'Jeddah' }] }, { key: calls[0]!.key, expected_subscription_revision: 5, add: [{ name: 'Jeddah' }] }])
    expect(orders.size).toBe(1); expect(state.failure.value).toBeNull()
    expect(navigateTo).toHaveBeenCalledExactlyOnceWith({ path: '/subscription/status', query: { order: 'order-1' } })
  })
  const branch = { id: 'b-1', name: 'Jeddah' }
  it.each(['archive', 'restore'] as const)('%ss the branch once, with the same key on the newer revision', async kind => {
    const browser = session({ places: 2, used: 1, lostAnswers: 1 }), { calls, orders, navigateTo } = browser
    const state = await load(LIST_PAGE, browser)
    state.changing.value = { kind, branch }
    await state.apply()
    expect(state.failed.value).toBe('failed')
    await state.apply()
    expect(calls.map(call => [call.key, call.expected_subscription_revision, call[kind]])).toEqual([[calls[0]!.key, 4, ['b-1']], [calls[0]!.key, 5, ['b-1']]])
    expect(orders.size).toBe(1)
    expect(navigateTo).toHaveBeenCalledExactlyOnceWith({ path: '/subscription/status', query: { order: 'order-1' } })
  })
  it.each(['archive', 'restore'] as const)('%ss again as a new order once the branch was changed back elsewhere', async kind => {
    const browser = session({ places: 2, used: 1, lostAnswers: 1 })
    for (let visit = 0; visit < 2; visit++) {
      const state = await load(LIST_PAGE, browser)
      state.changing.value = { kind, branch }
      await state.apply()
      browser.changedElsewhere()
    }
    expect(browser.orders.size).toBe(2)
    expect(browser.navigateTo).toHaveBeenCalledExactlyOnceWith({ path: '/subscription/status', query: { order: 'order-2' } })
  })
  it('adds the same two names again as a new order once both were archived', async () => {
    const browser = session({ places: 2, used: 0, lostAnswers: 1 })
    for (let visit = 0; visit < 2; visit++) {
      const state = await load(ADD_PAGE, browser)
      state.names.value = ['A', 'B']
      await state.create()
      browser.changedElsewhere()
    }
    expect(browser.orders.size).toBe(2)
    expect(browser.navigateTo).toHaveBeenCalledExactlyOnceWith({ path: '/subscription/status', query: { order: 'order-2' } })
  })
})
