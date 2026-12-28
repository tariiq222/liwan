import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CUSTOMER_INVOICE_MAX_PAGE } from '@liwan/commercial-contracts'
import * as routeListFilters from '../../composables/useRouteListFilters'
import { formatSubscriptionMoney, INVOICES_LIST_PATH } from '../../utils/subscription'

// Runs the scripts of the invoice pages; the list has the real list filters over a reactive route, and the control plane holds 101 invoices.
const TOTAL = 101
const scopes: Vue.EffectScope[] = []
beforeEach(() => { for (const name of ['computed', 'ref', 'watch'] as const) vi.stubGlobal(name, Vue[name]) })
afterEach(() => { scopes.splice(0).forEach(scope => scope.stop()); vi.unstubAllGlobals() })

async function setupPage(file: string, bindings: Record<string, unknown>) {
  const filename = resolve(import.meta.dirname, '../subscription/invoices', file)
  const source = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: file }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replaceAll('import.meta.client', 'false').replace('export default', 'return')
  const output = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  const shared = {
    ...routeListFilters, INVOICES_LIST_PATH, _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}],
    computed: Vue.computed, definePageMeta: () => {}, useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('ar') }), ...bindings,
  }
  const component = new Function(...Object.keys(shared), output)(...Object.values(shared))
  const scope = Vue.effectScope(); scopes.push(scope)
  return await scope.run(() => component.setup({}, { expose: () => {} }))
}

async function mount(page?: string, { allowed = true, hydrated = true } = {}) {
  const route = Vue.reactive({ path: INVOICES_LIST_PATH, hash: '', query: { page } as Record<string, string | undefined> })
  const replace = vi.fn(async (to: { query: Record<string, string | undefined> }) => { route.query = to.query })
  const isHydrated = Vue.ref(hydrated)
  vi.stubGlobal('useRoute', () => route)
  vi.stubGlobal('useRouter', () => ({ replace }))
  vi.stubGlobal('useHydrated', () => isHydrated)
  const invoices = vi.fn(async (query: { page: number; limit: number }) => ({ items: [{ id: `first-of-${query.page}` }], total: TOTAL }))
  const state = await setupPage('index.vue', {
    CUSTOMER_INVOICE_MAX_PAGE, formatSubscriptionMoney, invoiceStatusBadge: () => ({}), formatDate: String,
    useCustomerCapabilities: () => ({ can: () => allowed }), useSubscriptionApi: () => ({ invoices }),
    useAsyncData: async (_key: unknown, fetcher: () => Promise<unknown>, options: { immediate: boolean; watch: Vue.WatchSource[] }) => {
      const data = Vue.ref<unknown>(null)
      const refresh = async () => { data.value = await fetcher() }
      if (options.immediate) await refresh()
      Vue.watch(options.watch, refresh)
      return { data, pending: Vue.ref(false), error: Vue.ref(null), refresh }
    },
  })
  return { state, invoices, replace, route, isHydrated }
}
const settle = async () => { for (let i = 0; i < 5; i++) await Vue.nextTick() }

describe('the pages of the customer invoice list', () => {
  it('reads the page in the address and counts the pages of every invoice', async () => {
    const { state, invoices } = await mount('2')
    expect(invoices.mock.calls).toEqual([[{ page: 2, limit: 50 }]])
    expect([state.page.value, state.pages.value, state.total.value]).toEqual([2, 3, TOTAL])
  })
  it('reads the next page when the pager moves', async () => {
    const { state, invoices, route } = await mount()
    await state.update({ page: '3' }); await settle()
    expect(route.query.page).toBe('3')
    expect(invoices).toHaveBeenLastCalledWith({ page: 3, limit: 50 })
    expect(state.items.value).toEqual([{ id: 'first-of-3' }])
  })
  it('opens an invoice and its printable page with the way back to this page', async () => {
    const { state } = await mount('2')
    const query = { returnTo: '/subscription/invoices?page=2' }
    expect(state.invoiceTo({ id: 'i51' })).toEqual({ path: '/subscription/invoices/i51', query })
    expect(state.printTo({ id: 'i51' })).toEqual({ path: '/subscription/invoices/print/i51', query })
  })
  it('moves to the last page from one past it, and asks for no page the control plane refuses', async () => {
    const { state, invoices, route } = await mount(String(Number.MAX_SAFE_INTEGER))
    expect(invoices).toHaveBeenNthCalledWith(1, { page: CUSTOMER_INVOICE_MAX_PAGE, limit: 50 })
    await settle()
    expect(route.query.page).toBe('3'); expect(state.page.value).toBe(3)
    expect(invoices).toHaveBeenLastCalledWith({ page: 3, limit: 50 })
  })
  it('waits for hydration before it moves, so both renders show the same page', async () => {
    const { replace, isHydrated } = await mount('9', { hydrated: false })
    await settle()
    expect(replace).not.toHaveBeenCalled()
    isHydrated.value = true; await settle()
    expect(replace).toHaveBeenCalledWith({ path: INVOICES_LIST_PATH, query: { page: '3' }, hash: '' })
  })
  it.each(['0', '-1', '2.5', 'no'])('reads the first page for %s', async (page) => {
    expect((await mount(page)).invoices).toHaveBeenCalledWith({ page: 1, limit: 50 })
  })
  it('reads nothing without billing.read', async () => {
    expect((await mount('2', { allowed: false })).invoices).not.toHaveBeenCalled()
  })
})

it('leads from the printable page back to its invoice, which keeps the list page', async () => {
  const back = async (returnTo?: string) => (await setupPage('print/[id].vue', {
    useRoute: () => ({ params: { id: 'inv-1' }, query: { returnTo } }), useHydrated: () => Vue.ref(true), useSubscriptionApi: () => ({}), useCustomerCapabilities: () => ({ can: () => true }),
    useAsyncData: async () => ({ data: Vue.ref(null), error: Vue.ref(null), pending: Vue.ref(false), refresh: () => {} }), usePageHeader: () => {}, useEscapeBack: () => {},
  })).backTo.value
  expect(await back('/subscription/invoices?page=2')).toEqual({ path: '/subscription/invoices/inv-1', query: { returnTo: '/subscription/invoices?page=2' } })
  expect(await back('//external.test')).toEqual({ path: '/subscription/invoices/inv-1', query: { returnTo: INVOICES_LIST_PATH } })
})
