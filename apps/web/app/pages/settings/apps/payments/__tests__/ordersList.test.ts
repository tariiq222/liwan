import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as paymentOrders from '../../../../../composables/paymentOrders'
import * as routeListFilters from '../../../../../composables/useRouteListFilters'

type Attrs = Record<string, any>

interface Setup {
  query?: Record<string, string>
  allowed?: boolean
  data?: { items: object[]; total: number }
  pending?: boolean
  error?: unknown
}

/** Renders the page and keeps what it handed to each block, so a test can act on it. */
async function render({ query = {}, allowed = true, data, pending = false, error = null }: Setup = {}) {
  const replace = vi.fn()
  const route = { path: '/settings/apps/payments/orders', query, hash: '' }
  // The real last-page clamp runs; these are the Nuxt auto-imports its module calls.
  vi.stubGlobal('watch', Vue.watch)
  vi.stubGlobal('useRoute', () => route)
  vi.stubGlobal('useRouter', () => ({ replace }))
  const seen: { params?: () => object; selects: Attrs[]; table?: Attrs; footer?: Attrs; bar?: Attrs } = { selects: [] }
  const capture = (keep: (attrs: Attrs) => void) => Vue.defineComponent({
    inheritAttrs: false,
    setup: (_, { attrs, slots }) => () => {
      keep(attrs)
      return Vue.h('div', slots.default?.())
    },
  })
  const card = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', [slots.filters?.(), slots.default?.(), slots.footer?.()]) })
  const html = await renderShared(resolve(import.meta.dirname, '../orders/index.vue'), {}, {}, {
    hydrated: true,
    globals: {
      useI18n: () => ({ t: (key: string) => key }),
      useAccess: () => ({ can: () => allowed }),
      useRoute: () => route,
      useRouter: () => ({ replace }),
    },
    modules: {
      '@/components/payments/PaymentOrderTable.vue': { __esModule: true, default: capture((attrs) => { seen.table = attrs }) },
      '@/composables/paymentOrders': paymentOrders,
      '@/composables/useRouteListFilters': routeListFilters,
      '@/composables/usePaymentOrders': {
        usePaymentOrders: (params: () => object) => {
          seen.params = params
          return { data: Vue.ref(data), error: Vue.ref(error), isPending: Vue.ref(pending), isFetching: Vue.ref(pending), refetch: vi.fn() }
        },
      },
    },
    stubs: {
      SharedListPage: capture(() => undefined),
      SharedListCard: card,
      SharedFilterBar: capture((attrs) => { seen.bar = attrs }),
      SharedFilterField: capture(() => undefined),
      SharedForbiddenState: Vue.defineComponent({ setup: () => () => Vue.h('p', 'forbidden') }),
      SharedListFooter: capture((attrs) => { seen.footer = attrs }),
      USelect: capture((attrs) => { seen.selects.push(attrs) }),
    },
  })
  return { html, replace, seen }
}

const one = { items: [{ id: 7 }], total: 41 }

describe('online orders list page', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('asks the server for the filters and page of the address and shows them selected', async () => {
    const { seen } = await render({ query: { refund_due: 'true', needs_attention: 'false', state: 'cancelled', page: '2' }, data: one })
    expect(seen.params!()).toEqual({ refund_due: 'true', needs_attention: 'false', state: 'cancelled', limit: 20, offset: 20 })
    expect(seen.selects.map(select => select['model-value'])).toEqual(['true', 'false', 'cancelled'])
    expect(seen.footer).toMatchObject({ page: 2, pages: 3 })
    expect(seen.bar!['active-count']).toBe(3)
    expect(seen.table!['to-for'](7)).toEqual({ path: '/settings/apps/payments/orders/7', query: { refund_due: 'true', needs_attention: 'false', state: 'cancelled', page: '2' } })
  })

  it('writes a filter to the address and goes back to the first page', async () => {
    const { seen, replace } = await render({ query: { state: 'open', page: '3' } })
    seen.selects[0]!['onUpdate:modelValue']('true')
    expect(replace).toHaveBeenLastCalledWith({ query: { state: 'open', page: undefined, refund_due: 'true' } })
    seen.selects[2]!['onUpdate:modelValue']('all')
    expect(replace).toHaveBeenLastCalledWith({ query: { state: undefined, page: undefined } })
    seen.bar!.onClear()
    expect(replace).toHaveBeenLastCalledWith({ query: { state: undefined, page: undefined, refund_due: undefined, needs_attention: undefined } })
  })

  it('writes the page to the address', async () => {
    const { seen, replace } = await render({ query: { state: 'open' }, data: one })
    seen.footer!['onUpdate:page'](2)
    expect(replace).toHaveBeenLastCalledWith({ query: { state: 'open', page: '2' } })
  })

  it('replaces a page past the last one with the last page', async () => {
    const { replace } = await render({ query: { state: 'open', page: '99' }, data: { items: [], total: 41 } })
    expect(replace).toHaveBeenCalledExactlyOnceWith({ path: '/settings/apps/payments/orders', query: { state: 'open', page: '3' }, hash: '' })
  })

  it('tells an empty list from filters that match nothing', async () => {
    const empty = await render({ data: { items: [], total: 0 } })
    expect(empty.seen.table!['empty-text']).toBe('payments.onlineOrders.empty')
    expect(empty.seen.footer).toBeUndefined()
    const filtered = await render({ query: { state: 'open' }, data: { items: [], total: 0 } })
    expect(filtered.seen.table!['empty-text']).toBe('payments.onlineOrders.noResults')
  })

  it('hands loading and failure to the table', async () => {
    expect((await render({ pending: true })).seen.table!.loading).toBe(true)
    const failure = new Error('down')
    expect((await render({ error: failure })).seen.table!.error).toBe(failure)
  })

  it('shows only the forbidden state without the capability', async () => {
    const { html, seen } = await render({ allowed: false })
    expect(html).toContain('forbidden')
    expect(seen.table).toBeUndefined()
  })
})
