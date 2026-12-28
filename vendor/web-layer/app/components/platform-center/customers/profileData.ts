import type { ZodType } from 'zod'
import { PROFILE_PAGE_SIZE, profileOwnedRows } from './profile.ts'

export type ProfileRead = (path: string, query?: Record<string, unknown>) => Promise<unknown>
export type ProfileSource<T> = { items: T[]; complete: boolean; error?: unknown }

/** Bounded pagination. A transport interruption retains verified rows, but a malformed or foreign row invalidates the source. */
export async function profileReadPages<T extends { id: number }>(
  read: ProfileRead, path: string, schema: ZodType<{ items: T[]; total: number }>, query: Record<string, unknown>,
  customerId: number, owner: (row: T) => number | null | undefined, maxPages = 40,
): Promise<ProfileSource<T>> {
  const items: T[] = []
  const ids = new Set<number>()
  for (let page = 0; page < maxPages; page++) {
    let raw: unknown
    try { raw = await read(path, { ...query, limit: PROFILE_PAGE_SIZE, offset: items.length }) }
    catch (error) {
      if (!items.length || profileAuthorizationError(error) || (error as { name?: string })?.name === 'AbortError') throw error
      return { items, complete: false, error }
    }
    const result = schema.parse(raw)
    profileOwnedRows(result.items, customerId, owner)
    if (result.items.some(row => ids.has(row.id))) return { items, complete: false }
    for (const row of result.items) { ids.add(row.id); items.push(row) }
    if (items.length >= result.total) return { items, complete: items.length === result.total }
    if (!result.items.length) return { items, complete: false }
  }
  return { items, complete: false }
}

/** Authorization refusals invalidate a source, including pages returned before the refusal. */
export function profileAuthorizationError(error: unknown): boolean {
  const candidate = error as { status?: number; statusCode?: number; response?: { status?: number } } | null
  return [candidate?.status, candidate?.statusCode, candidate?.response?.status].some(status => status === 401 || status === 403)
}

/** Read independent state snapshots in small batches, keeping the input order and explicit failures. */
export async function profileReadBatches<T, R>(items: readonly T[], read: (item: T) => Promise<R>, size = 8): Promise<PromiseSettledResult<R>[]> {
  const results: PromiseSettledResult<R>[] = []
  const batchSize = Math.max(1, Math.floor(size))
  for (let offset = 0; offset < items.length; offset += batchSize) results.push(...await Promise.allSettled(items.slice(offset, offset + batchSize).map(read)))
  return results
}
