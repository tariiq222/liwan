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
const deferred = <T>() => { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done }); return { promise, resolve } }
const branchQuote = (id = 'q1', revision = 7, subscriptionId: string | null = 's1') => ({ id, expires_at: '2099-01-01', subscription_id: subscriptionId, expected_subscription_revision: revision })
const branch = { id: 'b1', name: 'Branch' }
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
  const bindings = { ...subscription, BRANCH_NAME_MAX_LENGTH, branchNameSchema, _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}], ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, onBeforeUnmount: () => {}, definePageMeta: () => {}, useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true), useSubscriptionApi: () => api, useCustomerCapabilities: () => ({ can: () => true, vendorSupport: Vue.ref(false) }), navigateTo: vi.fn(), payPath: (id: string) => `/subscription/pay/${id}`, useAsyncData: async (_key: unknown, fn: () => Promise<unknown>) => ({ data: Vue.ref(await fn()), error: Vue.ref(null), pending: Vue.ref(false), refresh: vi.fn() }) }
  const component = new Function(...Object.keys(bindings), ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText)(...Object.values(bindings))
  const scope = Vue.effectScope(); scopes.push(scope)
  return { state: await scope.run(() => component.setup({}, { expose: () => {} })), api, sub }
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
