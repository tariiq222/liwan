import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { BRANCH_NAME_MAX_LENGTH, branchNameSchema } from '@liwan/commercial-contracts'
import * as subscription from '../../utils/subscription'

const scopes: Vue.EffectScope[] = []
afterEach(() => scopes.splice(0).forEach(scope => scope.stop()))
const deferred = <T>() => { let resolve!: (value: T) => void; let reject!: (cause: unknown) => void; const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail }); return { promise, resolve, reject } }
const branchQuote = (id = 'q1', revision = 7, subscriptionId: string | null = 's1') => ({ id, expires_at: '2099-01-01', subscription_id: subscriptionId, expected_subscription_revision: revision })
const branch = { id: 'b1', name: 'Branch' }
const refusal = (statusCode: number, code: string) => Object.assign(new Error(code), { statusCode, data: { data: { code } } })
const file = (kind: string) => kind === 'add' ? 'branches/new.vue' : 'branches.vue'
async function review(state: any, kind: string) {
  if (kind === 'add') { state.names.value = ['Riyadh']; await Vue.nextTick(); await state.review() }
  else await state.openChange(kind, branch)
}
const accept = (state: any, kind: string) => kind === 'add' ? state.accept() : state.archiveBranch()
async function page(path: string, answer?: Promise<unknown>) {
  const descriptor = parse(readFileSync(resolve(import.meta.dirname, '../subscription', path), 'utf8')).descriptor
  const source = compileScript(descriptor, { id: path }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const sub = { id: 's1', revision: 7 }
  const api = { subscription: vi.fn(async () => sub), branches: vi.fn(async () => ({ items: [] })), branchQuote: vi.fn(async () => answer ? await answer : branchQuote()), accept: vi.fn(async (_action: string, _body: { quote_id: string; expected_subscription_revision: number }) => ({ order: { id: 'o1', payment_state: 'paid' } })), done: vi.fn() }
  const navigateTo = vi.fn()
  const bindings = { ...subscription, BRANCH_NAME_MAX_LENGTH, branchNameSchema, _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}], ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, onBeforeUnmount: () => {}, definePageMeta: () => {}, useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true), useSubscriptionApi: () => api, useCustomerCapabilities: () => ({ can: () => true, vendorSupport: Vue.ref(false) }), navigateTo, payPath: (id: string) => `/subscription/pay/${id}`, useAsyncData: async (_key: unknown, fn: () => Promise<unknown>) => ({ data: Vue.ref(await fn()), error: Vue.ref(null), pending: Vue.ref(false), refresh: vi.fn() }) }
  const component = new Function(...Object.keys(bindings), ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText)(...Object.values(bindings))
  const scope = Vue.effectScope(); scopes.push(scope)
  return { state: await scope.run(() => component.setup({}, { expose: () => {} })), api, sub, navigateTo }
}
it('quotes added branches using only branch operations and accepts the quoted revision', async () => {
  const { state, api, sub } = await page('branches/new.vue')
  state.names.value = [' Riyadh ']; await Vue.nextTick(); await state.review()
  expect(api.branchQuote).toHaveBeenCalledWith({ add: [{ name: 'Riyadh' }], archive: [], restore: [] })
  sub.revision = 8
  await state.accept()
  expect(api.accept).toHaveBeenCalledWith(expect.any(String), { quote_id: 'q1', expected_subscription_revision: 7 })
})
it('blocks an overlong branch name and quotes a name at the exact maximum length', async () => {
  const { state, api } = await page('branches/new.vue')
  const name = 'ب'.repeat(BRANCH_NAME_MAX_LENGTH)
  state.names.value = [`${name}ب`]; await Vue.nextTick(); await state.review()
  expect(api.branchQuote).not.toHaveBeenCalled()
  expect(state.quote.value).toBeNull()
  state.names.value = [name]; await Vue.nextTick(); await state.review()
  expect(api.branchQuote).toHaveBeenCalledTimes(1)
  expect(api.branchQuote).toHaveBeenCalledWith({ add: [{ name }], archive: [], restore: [] })
  await state.accept()
  expect(api.accept).toHaveBeenCalledWith(expect.any(String), { quote_id: 'q1', expected_subscription_revision: 7 })
})
it.each(['archive', 'restore'])('quotes %s using only branch operations', async kind => {
  const { state, api } = await page('branches.vue')
  await state.openChange(kind, { id: 'b1', name: 'Branch' })
  expect(api.branchQuote).toHaveBeenCalledWith({ add: [], archive: kind === 'archive' ? ['b1'] : [], restore: kind === 'restore' ? ['b1'] : [] })
})
it.each(['add', 'archive', 'restore'])('accepts the newer revision returned by a %s quote', async kind => {
  const answer = deferred<unknown>()
  const { state, api, sub } = await page(kind === 'add' ? 'branches/new.vue' : 'branches.vue', answer.promise)
  const reviewing = review(state, kind)
  await Vue.nextTick()
  answer.resolve(branchQuote('q8', 8)); await reviewing
  sub.revision = 9
  await accept(state, kind)
  expect(api.accept).toHaveBeenCalledWith(expect.any(String), { quote_id: 'q8', expected_subscription_revision: 8 })
})
it.each(['add', 'archive', 'restore'])('refuses a %s quote for another or missing subscription', async kind => {
  for (const subscriptionId of ['s2', null]) {
    const { state, api } = await page(kind === 'add' ? 'branches/new.vue' : 'branches.vue', Promise.resolve(branchQuote('wrong', 8, subscriptionId)))
    await review(state, kind)
    expect(state.quote.value).toBeNull()
    await accept(state, kind)
    expect(api.accept).not.toHaveBeenCalled()
  }
})
it.each(['add', 'archive', 'restore'])('keeps %s retries on one action and gives a new quote its own action', async kind => {
  const { state, api } = await page(kind === 'add' ? 'branches/new.vue' : 'branches.vue')
  api.accept.mockRejectedValue(new Error('network'))
  await review(state, kind)
  await accept(state, kind); await accept(state, kind)
  expect(api.accept.mock.calls[1]).toEqual(api.accept.mock.calls[0])
  api.branchQuote.mockResolvedValueOnce(branchQuote('q2'))
  await review(state, kind); await accept(state, kind)
  expect(api.accept.mock.calls[2]![0]).not.toBe(api.accept.mock.calls[0]![0])
  expect(api.accept.mock.calls[2]![1]).toEqual({ quote_id: 'q2', expected_subscription_revision: 7 })
})
it.each(['add', 'archive', 'restore'])('sends only one %s acceptance while the order is pending', async kind => {
  const result = deferred<{ order: { id: string; payment_state: string } }>()
  const { state, api } = await page(kind === 'add' ? 'branches/new.vue' : 'branches.vue')
  api.accept.mockImplementationOnce(() => result.promise)
  await review(state, kind)
  const pending = accept(state, kind)
  await accept(state, kind)
  expect(api.accept).toHaveBeenCalledTimes(1)
  result.resolve({ order: { id: 'o1', payment_state: 'paid' } }); await pending
  expect(api.done).toHaveBeenCalledWith(api.accept.mock.calls[0]![0])
})
it.each(['archive', 'restore'])('drops a late %s quote after another branch is selected', async kind => {
  const first = deferred<unknown>()
  const { state, api } = await page('branches.vue')
  api.branchQuote.mockImplementationOnce(() => first.promise)
  const pending = state.openChange(kind, branch)
  await Vue.nextTick()
  api.branchQuote.mockResolvedValueOnce(branchQuote('qB', 8))
  await state.openChange(kind, { id: 'b2', name: 'Other branch' })
  first.resolve(branchQuote('qA')); await pending
  await accept(state, kind)
  expect(api.accept).toHaveBeenCalledWith(expect.any(String), { quote_id: 'qB', expected_subscription_revision: 8 })
})
it('drops a quote answered after branch names change', async () => {
  const answer = deferred<unknown>()
  const { state, api } = await page('branches/new.vue', answer.promise)
  state.names.value = ['A']; await Vue.nextTick()
  const review = state.review()
  state.names.value = ['B']; await Vue.nextTick()
  answer.resolve(branchQuote('qA')); await review
  expect(state.quote.value).toBeNull()
  await state.accept(); expect(api.accept).not.toHaveBeenCalled()
})
it.each(['archive', 'restore'])('drops a %s quote answered after the confirmation was closed', async kind => {
  const answer = deferred<unknown>()
  const { state } = await page('branches.vue', answer.promise)
  const opening = state.openChange(kind, branch)
  await Vue.nextTick()
  state.closeArchive()
  answer.resolve(branchQuote('qA')); await opening
  expect(state.archiving.value).toBeNull()
  expect(state.quote.value).toBeNull()
  expect(state.archiveBusy.value).toBe(false)
})
it.each(['add', 'archive', 'restore'])('never accepts an expired %s quote', async kind => {
  const { state, api } = await page(file(kind))
  api.branchQuote.mockResolvedValueOnce({ ...branchQuote('old'), expires_at: '2000-01-01' })
  await review(state, kind)
  expect(state.quote.value.id).toBe('old')
  await accept(state, kind)
  expect(api.accept).not.toHaveBeenCalled()
  // The confirmation asks for a new price by itself; the form drops the old one until the customer asks again.
  if (kind === 'add') { expect(state.quote.value).toBeNull(); await review(state, kind) }
  expect(state.quote.value.id).toBe('q1')
  await accept(state, kind)
  expect(api.accept).toHaveBeenCalledWith(expect.any(String), { quote_id: 'q1', expected_subscription_revision: 7 })
})
it.each(['add', 'archive', 'restore'])('drops a %s quote refused with 409 and keeps it after another failure', async kind => {
  const { state, api, navigateTo } = await page(file(kind))
  await review(state, kind)
  api.accept.mockRejectedValueOnce(refusal(503, 'unavailable'))
  await accept(state, kind)
  expect(state.quote.value.id).toBe('q1')
  api.accept.mockRejectedValueOnce(refusal(409, 'requote_required'))
  await accept(state, kind)
  expect(state.quote.value).toBeNull()
  expect(state.failureMessage.value).toBe(kind === 'add' ? 'subscription.change.failed' : 'subscription.branches.refusals.failed')
  await accept(state, kind)
  expect(api.accept).toHaveBeenCalledTimes(2)
  expect(api.done).not.toHaveBeenCalled()
  expect(navigateTo).not.toHaveBeenCalled()
})
it.each([['paid', { path: '/subscription/status', query: { order: 'o1' } }], ['awaiting_payment', '/subscription/pay/o1']])('follows a %s order from both pages', async (payment_state, target) => {
  for (const kind of ['add', 'archive', 'restore']) {
    const { state, api, navigateTo } = await page(file(kind))
    api.accept.mockResolvedValueOnce({ order: { id: 'o1', payment_state } })
    await review(state, kind); await accept(state, kind)
    expect(navigateTo).toHaveBeenCalledWith(target)
  }
})
it('tells the customer to change a name that is taken when adding a branch', async () => {
  const { state, api } = await page('branches/new.vue')
  await review(state, 'add')
  api.accept.mockRejectedValueOnce(refusal(409, 'branch_name_taken'))
  await accept(state, 'add')
  expect(state.failureMessage.value).toBe('subscription.branches.refusals.new_name_taken')
})
it('explains the extra-branch limit when the added branch is quoted', async () => {
  const { state, api } = await page('branches/new.vue')
  api.branchQuote.mockRejectedValueOnce(refusal(422, 'branch_limit_exceeded'))
  await review(state, 'add')
  expect(state.failureMessage.value).toBe('subscription.branches.refusals.branch_limit_exceeded')
})
it.each(['subscription_change_pending', 'subscription_cancelling', 'subscription_suspended', 'root_company_required', 'support_cannot_decide', 'lock_pending', 'trial_ending'])('explains %s on both pages', async code => {
  for (const kind of ['add', 'archive', 'restore']) {
    const { state, api } = await page(file(kind))
    api.branchQuote.mockRejectedValueOnce(refusal(409, code))
    await review(state, kind)
    expect(state.failureMessage.value).toBe(subscription.refusalKey(code))
  }
})
it.each(['branch_name_taken', 'branch_limit_exceeded', 'branch_not_archived'])('explains %s when a branch is restored', async code => {
  const { state, api } = await page('branches.vue')
  api.branchQuote.mockRejectedValueOnce(refusal(409, code))
  await review(state, 'restore')
  expect(state.failureMessage.value).toBe(`subscription.branches.refusals.${code}`)
})
it.each(['archive', 'restore'])('keeps a late %s acceptance failure out of the confirmation of another branch', async kind => {
  const first = deferred<never>()
  const { state, api } = await page('branches.vue')
  api.accept.mockImplementationOnce(() => first.promise)
  await state.openChange(kind, branch)
  const pending = accept(state, kind)
  state.closeArchive()
  const second = deferred<unknown>()
  api.branchQuote.mockImplementationOnce(() => second.promise)
  const opening = state.openChange(kind, { id: 'b2', name: 'Other branch' })
  await Vue.nextTick()
  first.reject(refusal(409, 'branch_name_taken')); await pending
  expect(state.archiveFailed.value).toBeNull()
  expect(state.archiveBusy.value).toBe(true)
  second.resolve(branchQuote('qB', 8)); await opening
  expect(state.quote.value.id).toBe('qB')
  expect(state.archiveBusy.value).toBe(false)
})
it('still follows an order placed after its confirmation was closed', async () => {
  const result = deferred<{ order: { id: string; payment_state: string } }>()
  const { state, api, navigateTo } = await page('branches.vue')
  api.accept.mockImplementationOnce(() => result.promise)
  await state.openChange('restore', branch)
  const pending = accept(state, 'restore')
  state.closeArchive()
  result.resolve({ order: { id: 'o1', payment_state: 'paid' } }); await pending
  expect(api.done).toHaveBeenCalledTimes(1)
  expect(navigateTo).toHaveBeenCalledWith({ path: '/subscription/status', query: { order: 'o1' } })
})
