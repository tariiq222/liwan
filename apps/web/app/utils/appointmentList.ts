/** Rows per page of the staff bookings list. */
export const APPOINTMENT_PAGE_SIZE = 25

/** Maximum rows fetched when client-side search is active (matches backend `MAX_PAGE_LIMIT = 200`). */
export const APPOINTMENT_SEARCH_LIMIT = 200

/** Slices a client-filtered collection into one page with matching total and page count. */
export function paginateClientFilter<T>(
  filtered: readonly T[],
  offset: number,
  pageSize = APPOINTMENT_PAGE_SIZE,
): { items: T[]; total: number; page: number; pages: number } {
  const total = filtered.length
  const safeOffset = Math.max(0, offset)
  const pages = Math.max(1, Math.ceil(total / pageSize))
  const page = Math.floor(safeOffset / pageSize) + 1
  return {
    items: filtered.slice(safeOffset, safeOffset + pageSize),
    total,
    page,
    pages,
  }
}

/**
 * The next URL query after a filter change: unrelated keys stay, a cleared value leaves the URL, and the list returns
 * to its first page unless the change pages itself (an offset from the old filter would land on an empty page).
 */
export function appointmentListQuery(
  query: Record<string, unknown>,
  patch: Record<string, string | null | undefined>,
  resetOffset = true,
): Record<string, unknown> {
  const next: Record<string, unknown> = { ...query }
  if (resetOffset && !('offset' in patch)) delete next.offset
  for (const [key, value] of Object.entries(patch)) {
    if (value) next[key] = value
    else delete next[key]
  }
  return next
}
