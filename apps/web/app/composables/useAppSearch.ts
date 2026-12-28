import { useInfiniteQuery, useQueryClient, type QueryClient } from '@tanstack/vue-query'
import type { ComputedRef, MaybeRefOrGetter, Ref } from 'vue'
import { computed, effectScope, onScopeDispose, shallowRef, toValue, watch } from 'vue'
import type { ZodType } from 'zod'
import { searchProviders } from '../modules/surfaces'
import type { AppSearchApi, AppSearchProvider, AppSearchRow } from '../modules/types'
import { searchFolded } from '../utils/searchFold'

export interface AppSearchSection {
  provider: AppSearchProvider
  rows: ComputedRef<AppSearchRow[]>
  /** The provider's first page, before the client filter (for the truncation notice). */
  truncated: ComputedRef<boolean>
  loading: ComputedRef<boolean>
  /** Loading, or waiting for the debounce on a server-side search. */
  waiting: ComputedRef<boolean>
  error: ComputedRef<unknown>
  hasNext: ComputedRef<boolean>
  fetchingNext: ComputedRef<boolean>
  refetch: () => unknown
  fetchNext: () => unknown
  visible: ComputedRef<boolean>
}

/** The provider's fetcher with vue-query's abort signal, so a superseded term's request is cancelled. */
function withSignal(api: AppSearchApi, signal: AbortSignal): AppSearchApi {
  return <T>(url: string, options: { query?: Record<string, unknown>; schema: ZodType<T>; signal?: AbortSignal }) =>
    api(url, { ...options, signal })
}

interface AppSearchOptions {
  term: Ref<string>
  debounced: Ref<string>
  gate: MaybeRefOrGetter<boolean>
  requireTerm: boolean
  provider?: MaybeRefOrGetter<string | undefined>
  can: (capability: string) => boolean
  api: AppSearchApi
}

function createSearchQuery(provider: AppSearchProvider, options: AppSearchOptions, client: QueryClient) {
  return useInfiniteQuery({
    queryKey: computed(() => provider.queryKey(provider.serverSearch ? options.debounced.value : '')),
    queryFn: ({ pageParam, signal }) => provider.search(withSignal(options.api, signal), provider.serverSearch ? options.debounced.value : '', pageParam),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      if (last.nextOffset !== undefined) return last.nextOffset
      if (last.total === undefined) return undefined
      const loaded = pages.reduce((count, page) => count + page.rows.length, 0)
      return loaded < last.total ? loaded : undefined
    },
  }, client)
}

/**
 * Stable sections for the dialog and standalone page. A provider owns an observer only while
 * its surface, permission and term allow a search; closing or revoking access disposes it.
 */
export function useAppSearch(options: AppSearchOptions): AppSearchSection[] {
  const { term, debounced, can } = options
  // Capture the mounted session's client in setup. Opening the palette later has no injection
  // context; each observer instead runs in an explicitly owned, disposable effect scope.
  const client = useQueryClient()
  const entries = searchProviders().map((provider) => {
    const visible = computed(() => can(provider.capability) && (!toValue(options.provider) || toValue(options.provider) === provider.id))
    const query = shallowRef<ReturnType<typeof createSearchQuery>>()
    let scope: ReturnType<typeof effectScope> | undefined
    function activate(active: boolean) {
      if (active === !!scope) return
      if (!active) {
        scope?.stop()
        scope = undefined
        query.value = undefined
        return
      }
      scope = effectScope(true)
      query.value = scope.run(() => createSearchQuery(provider, options, client))
    }
    const all = computed(() => (query.value?.data.value?.pages ?? []).flatMap(page => page.rows))
    const settled = computed(() => !!term.value && term.value === debounced.value)
    const rows = computed(() => {
      if (!visible.value) return []
      if (provider.serverSearch) return settled.value ? all.value : []
      // Arabic folds before the compare: «اعدادات» finds «إعدادات», «مهمه» finds «مهمة».
      return all.value.filter(row => searchFolded(row.label, term.value))
    })
    const loading = computed(() => query.value?.isLoading.value ?? false)
    const section: AppSearchSection = {
      provider,
      rows,
      truncated: computed(() => !!query.value?.data.value?.pages[0]?.truncated),
      loading,
      waiting: computed(() => provider.serverSearch ? !!term.value && (term.value !== debounced.value || loading.value) : loading.value),
      error: computed(() => query.value?.error.value),
      hasNext: computed(() => !!query.value?.hasNextPage.value),
      fetchingNext: computed(() => !!query.value?.isFetchingNextPage.value),
      refetch: () => query.value?.refetch(),
      fetchNext: () => query.value?.fetchNextPage(),
      visible,
    }
    return { section, activate }
  })
  // One watcher for the whole surface, with no per-provider reactive subscriptions while it
  // is closed. The flags also remove observers immediately when a provider becomes private.
  watch(() => toValue(options.gate) && (!options.requireTerm || !!debounced.value)
    ? entries.map(entry => entry.section.visible.value)
    : [], flags => entries.forEach((entry, index) => entry.activate(!!flags[index])), { immediate: true, flush: 'sync' })
  onScopeDispose(() => entries.forEach(entry => entry.activate(false)))
  return entries.map(entry => entry.section)
}
