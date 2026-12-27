import type { AppCountQuery, AppSearchApi } from './types'

/** Preserve typed projections while sharing the complete validated response in the query cache. */
export function appSummary<T>(queryKey: readonly unknown[], load: (api: AppSearchApi) => Promise<T>) {
  return (select: (response: T) => number | null): AppCountQuery => ({
    queryKey, load, select: response => select(response as T),
  })
}
