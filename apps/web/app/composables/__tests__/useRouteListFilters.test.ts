import * as Vue from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { listFilterQuery, listLocation, listPageNumber, pageBeyondLast, safeListReturnTo, singleQueryValue, useLastPageClamp, useRouteListFilters } from '../useRouteListFilters'

const safe = (value: unknown, fallback: string) => (typeof value === 'string' && value.startsWith('/operations') ? value : fallback)

describe('list filter query', () => {
  it('reads the route query of a normal list', () => {
    const query = { q: 'a', returnTo: '/operations?q=b' }
    expect(listFilterQuery(query, false, '/operations', safe)).toBe(query)
  })
  it('reads the returnTo query behind a create panel', () => {
    expect(listFilterQuery({ returnTo: '/operations?q=b&page=2#x' }, true, '/operations', safe)).toEqual({ q: 'b', page: '2' })
  })
  it('falls back when the returnTo is not a list of this module', () => {
    expect(listFilterQuery({ returnTo: 'https://evil.test/?q=b' }, true, '/operations', safe)).toEqual({})
  })
  it('clamps the page to a positive integer', () => {
    expect([listPageNumber('3'), listPageNumber('0'), listPageNumber('x'), listPageNumber(undefined), listPageNumber('1.5')]).toEqual([3, 1, 1, 1, 1])
  })
})

describe('list address helpers', () => {
  it('reads the first string of a query entry and nothing else', () => {
    expect([singleQueryValue('a'), singleQueryValue(['b', 'c']), singleQueryValue([1]), singleQueryValue(undefined), singleQueryValue(null)]).toEqual(['a', 'b', '', '', ''])
  })
  it('builds a list location from the list keys only, encoded, with the hash', () => {
    expect(listLocation('/things', ['q', 'page'], { q: 'منى', page: ['2', '3'], returnTo: '/x', view: 'board' }, '#top')).toBe('/things?q=%D9%85%D9%86%D9%89&page=2#top')
    expect(listLocation('/things', ['q'], { q: '' })).toBe('/things')
  })
  it('accepts a return address only under the list path, else answers the list path', () => {
    expect([
      safeListReturnTo('/things', '/things'),
      safeListReturnTo('/things', '/things?q=a'),
      safeListReturnTo('/things', '/things#top'),
      safeListReturnTo('/things', '/things/4'),
      safeListReturnTo('/things', '/thingsx'),
      safeListReturnTo('/things', '//evil.example/things'),
      safeListReturnTo('/things', 'https://evil.test/things'),
      safeListReturnTo('/things', undefined),
    ]).toEqual(['/things', '/things?q=a', '/things#top', '/things', '/things', '/things', '/things', '/things'])
  })
})

describe('a page past the last one', () => {
  it('names the last page, never an empty one', () => {
    expect([pageBeyondLast(99, 30, 50), pageBeyondLast(2, 30, 50), pageBeyondLast(1, 0, 50), pageBeyondLast(3, 120, 50), pageBeyondLast(4, 120, 50), pageBeyondLast(2, 100, 50)]).toEqual([1, 1, null, null, 3, null])
  })

  it('replaces the route with the last page and keeps the other query parameters', async () => {
    const replace = vi.fn()
    const route = Vue.reactive({ path: '/list', hash: '#x', query: { status: 'approved', page: '99' } as Record<string, string | undefined> })
    vi.stubGlobal('useRoute', () => route)
    vi.stubGlobal('useRouter', () => ({ replace }))
    vi.stubGlobal('watch', Vue.watch)
    const total = Vue.ref<number | undefined>(undefined)
    useLastPageClamp({ page: () => listPageNumber(route.query.page), total: () => total.value, pageSize: 50 })
    expect(replace).not.toHaveBeenCalled()
    total.value = 120
    await Vue.nextTick()
    expect(replace).toHaveBeenLastCalledWith({ path: '/list', query: { status: 'approved', page: '3' }, hash: '#x' })
    total.value = 30
    await Vue.nextTick()
    expect(replace).toHaveBeenLastCalledWith({ path: '/list', query: { status: 'approved', page: undefined }, hash: '#x' })
    vi.unstubAllGlobals()
  })
})

describe('the search box while a navigation is pending', () => {
  type Location = { path: string; hash: string; query: Record<string, string | undefined> }
  const renderer = Vue.createRenderer<object, object>({
    createElement: () => ({}), createText: () => ({}), createComment: () => ({}), setText: () => {}, setElementText: () => {},
    insert: () => {}, remove: () => {}, parentNode: () => null, nextSibling: () => null, patchProp: () => {},
  })
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

  // A router whose navigations stay pending until the test lands them, as the route guard's identity read makes them.
  function mount() {
    const route = Vue.reactive<Location>({ path: '/list', hash: '', query: {} })
    const currentRoute = Vue.shallowRef<Location>({ path: '/list', hash: '', query: {} })
    let start: (to: Location) => void = () => {}
    let after: (to: Location, from: Location, failure?: unknown) => void = () => {}
    let pending: Location | undefined
    const navigate = (to: Location) => { pending = to; start(to) }
    const replace = vi.fn(async (to: Location) => { navigate(to) })
    for (const [name, value] of Object.entries({
      ref: Vue.ref, computed: Vue.computed, watch: Vue.watch,
      useRoute: () => route, useHydrated: () => Vue.ref(true),
      useRouter: () => ({ currentRoute, replace, afterEach: (handler: typeof after) => { after = handler; return () => {} }, onError: () => () => {} }),
      useNuxtApp: () => ({ hook: (_: string, handler: typeof start) => { start = handler; return () => {} } }),
    })) vi.stubGlobal(name, value)
    let filters!: ReturnType<typeof useRouteListFilters>
    renderer.createApp({ setup() { filters = useRouteListFilters({ fallbackPath: () => '/list', safeReturnTo: (_, fallback) => fallback }); return () => null } }).mount({})
    async function land() {
      const to = pending!
      const from = currentRoute.value
      pending = undefined
      currentRoute.value = to
      Object.assign(route, to)
      after(to, from)
      await Vue.nextTick()
    }
    async function type(value: string) {
      filters.search.value = value
      await vi.advanceTimersByTimeAsync(300)
    }
    return { filters, replace, navigate, land, type }
  }

  it('keeps what was typed after a write started, then writes it once that write lands', async () => {
    const list = mount()
    await list.type('أحمد')
    list.filters.search.value = 'أحمد علي'
    await list.land()
    expect(list.filters.search.value).toBe('أحمد علي')
    await vi.advanceTimersByTimeAsync(300)
    expect(list.replace).toHaveBeenLastCalledWith(expect.objectContaining({ query: { q: 'أحمد علي', page: undefined } }))
    await list.land()
    expect(list.filters.search.value).toBe('أحمد علي')
    expect(list.replace).toHaveBeenCalledTimes(2)
  })

  it('holds a write that comes due during a pending write and sends it afterwards', async () => {
    const list = mount()
    await list.type('أحمد')
    await list.type('')
    expect(list.replace).toHaveBeenCalledTimes(1)
    await list.land()
    expect(list.filters.search.value).toBe('')
    expect(list.replace).toHaveBeenLastCalledWith(expect.objectContaining({ query: { q: undefined, page: undefined } }))
  })

  it('does not cancel a navigation away with a debounced write', async () => {
    const list = mount()
    list.filters.search.value = 'أحمد'
    list.navigate({ path: '/list/7', hash: '', query: {} })
    await vi.advanceTimersByTimeAsync(300)
    await list.land()
    expect(list.replace).not.toHaveBeenCalled()
  })

  it('follows a search brought by another navigation', async () => {
    const list = mount()
    list.navigate({ path: '/list', hash: '', query: { q: 'منى' } })
    await list.land()
    expect(list.filters.search.value).toBe('منى')
  })
})
