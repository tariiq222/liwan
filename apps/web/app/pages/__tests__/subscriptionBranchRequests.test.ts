import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import * as subscription from '../../utils/subscription'

const scopes: Vue.EffectScope[] = []
afterEach(() => scopes.splice(0).forEach(scope => scope.stop()))
const deferred = <T>() => { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done }); return { promise, resolve } }
async function page(path: string, answer?: Promise<unknown>) {
  const descriptor = parse(readFileSync(resolve(import.meta.dirname, '../subscription', path), 'utf8')).descriptor
  const source = compileScript(descriptor, { id: path }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const sub = { id: 's1', revision: 7 }
  const api = { subscription: vi.fn(async () => sub), branches: vi.fn(async () => ({ items: [] })), branchQuote: vi.fn(async () => answer ? await answer : { id: 'q1', expires_at: '2099-01-01' }), accept: vi.fn(async () => ({ order: { id: 'o1', payment_state: 'paid' } })), done: vi.fn() }
  const bindings = { ...subscription, _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}], ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, onBeforeUnmount: () => {}, definePageMeta: () => {}, useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true), useSubscriptionApi: () => api, useCustomerCapabilities: () => ({ can: () => true, vendorSupport: Vue.ref(false) }), navigateTo: vi.fn(), payPath: (id: string) => `/subscription/pay/${id}`, useAsyncData: async (_key: unknown, fn: () => Promise<unknown>) => ({ data: Vue.ref(await fn()), error: Vue.ref(null), pending: Vue.ref(false), refresh: vi.fn() }) }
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
it.each(['archive', 'restore'])('quotes %s using only branch operations', async kind => {
  const { state, api } = await page('branches.vue')
  await state.openChange(kind, { id: 'b1', name: 'Branch' })
  expect(api.branchQuote).toHaveBeenCalledWith({ add: [], archive: kind === 'archive' ? ['b1'] : [], restore: kind === 'restore' ? ['b1'] : [] })
})
it('drops a quote answered after branch names change', async () => {
  const answer = deferred<unknown>()
  const { state, api } = await page('branches/new.vue', answer.promise)
  state.names.value = ['A']; await Vue.nextTick()
  const review = state.review()
  state.names.value = ['B']; await Vue.nextTick()
  answer.resolve({ id: 'qA', expires_at: '2099-01-01' }); await review
  expect(state.quote.value).toBeNull()
  await state.accept(); expect(api.accept).not.toHaveBeenCalled()
})
