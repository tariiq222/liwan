import { refDebounced } from '@vueuse/core'
import { onBeforeUnmount, onMounted } from 'vue'

import { liveHash } from './nav/settingsScroll'

const SEARCH_DEBOUNCE_MS = 300

type Query = Record<string, unknown>

/**
 * The filters a list reads: its own route query, or, when the list is only the backdrop of a create panel
 * (`background`), the query carried in the panel's `returnTo`.
 */
export function listFilterQuery(query: Query, background: boolean, fallbackPath: string, safeReturnTo: (value: unknown, fallback: string) => string): Query {
  if (!background || typeof query.returnTo !== 'string') return query
  const search = safeReturnTo(query.returnTo, fallbackPath).split('?')[1]?.split('#')[0] ?? ''
  return Object.fromEntries(new URLSearchParams(search))
}

/** The one string of a query entry: a repeated key answers its first value, anything else answers ''. */
export function singleQueryValue(value: unknown): string {
  return typeof value === 'string' ? value : Array.isArray(value) && typeof value[0] === 'string' ? value[0] : ''
}

/** The list address of a route's query with only the list's own keys, kept as the create panel's and a record's way back. */
export function listLocation(path: string, keys: readonly string[], query: Query, hash = ''): string {
  const search = new URLSearchParams()
  for (const key of keys) {
    const value = singleQueryValue(query[key])
    if (value) search.set(key, value)
  }
  return `${path}${search.size ? `?${search}` : ''}${hash}`
}

/** A return address that is the list at `path` (with or without its query or hash), else `path` itself. */
export function safeListReturnTo(path: string, value: unknown): string {
  return typeof value === 'string' && (value === path || value.startsWith(`${path}?`) || value.startsWith(`${path}#`)) ? value : path
}

export function listPageNumber(value: unknown) {
  const page = Number(value)
  return Math.max(1, Number.isSafeInteger(page) ? page : 1)
}

/** The last page of `total` rows when `page` lies beyond it (a stale or hand-typed `?page=`), otherwise null. */
export function pageBeyondLast(page: number, total: number, pageSize: number): number | null {
  const last = Math.max(1, Math.ceil(total / pageSize))
  return page > last ? last : null
}

/**
 * Replaces the route with the last page when the requested one is past it, so a list never shows an empty page (and
 * hides its pagination) for a `?page=` the data no longer reaches. The other query parameters stay. `total` is
 * undefined until the list has loaded.
 */
export function useLastPageClamp(source: { page: () => number; total: () => number | undefined; pageSize: number }) {
  const route = useRoute()
  const router = useRouter()
  watch(() => { const total = source.total(); return total === undefined ? null : pageBeyondLast(source.page(), total, source.pageSize) }, (last) => {
    if (last !== null) void router.replace({ path: route.path, query: { ...route.query, page: last > 1 ? String(last) : undefined }, hash: route.hash })
  }, { immediate: true })
}

/**
 * The shared `q` / `page` URL state of a paged list: a debounced search box that writes `?q=`, `update()` for any other key,
 * and the page number read back from the query. Writes wait for hydration, like every control.
 */
export function useRouteListFilters(options: { background?: () => boolean | undefined; fallbackPath: () => string; safeReturnTo: (value: unknown, fallback: string) => string; history?: 'push' | 'replace' }) {
  const route = useRoute()
  const router = useRouter()
  const hydrated = useHydrated()
  const filterQuery = computed(() => listFilterQuery(route.query, !!options.background?.(), options.fallbackPath(), options.safeReturnTo))
  const page = computed(() => listPageNumber(filterQuery.value.page))
  const committedSearch = computed(() => typeof filterQuery.value.q === 'string' ? filterQuery.value.q : '')
  const search = ref(committedSearch.value)
  // The searches this box wrote and the URL has not shown yet: their arrival never replaces what was typed since.
  const written = new Set<string>()
  watch(committedSearch, value => { if (!written.delete(value.trim())) search.value = value })
  async function update(values: Record<string, string | undefined>) {
    if (!hydrated.value) return
    // The hash of the address bar: a settings page's scroll-spy rewrites it without telling the router.
    const navigate = options.history === 'push' ? router.push : router.replace
    await navigate.call(router, { path: route.path, query: { ...route.query, ...values }, hash: liveHash(route.hash, import.meta.client ? location.hash : undefined) })
  }
  // A write started while another navigation is pending would cancel it (a row just clicked), so it waits for the outcome.
  let pending: unknown = null
  let held = false
  const searchOf = (location: { query: Query }) => singleQueryValue(location.query.q).trim()
  function writeSearch(current: string) {
    const value = search.value.trim()
    if (!hydrated.value || value === current) return
    written.add(value)
    void update({ q: value || undefined, page: undefined })
  }
  const debounced = refDebounced(search, SEARCH_DEBOUNCE_MS)
  watch(debounced, value => {
    if (pending) held = true
    else if (value.trim() !== committedSearch.value.trim()) writeSearch(committedSearch.value.trim())
  })
  const stops: Array<() => void> = []
  onMounted(() => {
    stops.push(
      useNuxtApp().hook('liwan:navigation:start', to => { pending = to }),
      router.afterEach((to, from, failure) => {
        // A superseded navigation fails while its successor is still pending.
        if (failure && to !== pending) return
        pending = null
        const resume = held
        held = false
        if (!resume) return
        // Leaving the list drops the draft, a navigation that brought its own search wins over it, and a refused write is not repeated.
        const own = written.has(searchOf(to))
        if (failure ? own && to.path === from.path : to.path !== from.path || (!own && searchOf(to) !== searchOf(from))) return
        writeSearch(searchOf(router.currentRoute.value))
      }),
      router.onError(() => { pending = null }),
    )
  })
  onBeforeUnmount(() => { for (const stop of stops) stop() })
  return { hydrated, filterQuery, page, search, committedSearch, update }
}
