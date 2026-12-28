export interface JourneyPerson { id: number; name: string }
export interface JourneyEvent {
  id: string
  at: string
  kind: string
  source: 'customer' | 'crm' | 'subscription' | 'workspace'
  actor: JourneyPerson | null
  detail?: string | null
  reference?: string
  subscriptionId?: number
  chargeId?: number | null
  fromStatus?: string | null
  toStatus?: string | null
  oldDate?: string | null
  newDate?: string | null
  ownerChange?: { oldOwner: JourneyPerson | null; newOwner: JourneyPerson | null }
}
export interface JourneySource { events: JourneyEvent[]; complete: boolean }
/** A page is cut only after every source has been merged. An unfinished source's oldest row is its watermark. */
export function chronologicalPage(sources: readonly JourneySource[], page: number, size: number) {
  const incomplete = sources.filter(source => !source.complete)
  const frontiers = incomplete.map(source => source.events.length ? Math.min(...source.events.map(event => Date.parse(event.at))) : Infinity)
  const frontier = frontiers.length ? Math.max(...frontiers) : -Infinity
  const unique = new Map<string, JourneyEvent>()
  for (const event of sources.flatMap(source => source.events)) {
    if (Number.isFinite(Date.parse(event.at)) && Date.parse(event.at) >= frontier) unique.set(event.id, event)
  }
  const events = [...unique.values()].sort((a, b) => Date.parse(b.at) - Date.parse(a.at) || a.id.localeCompare(b.id))
  const offset = (Math.max(1, page) - 1) * size
  return { items: events.slice(offset, offset + size), total: events.length, complete: !incomplete.length }
}

/** Only stable, disjoint offset pages can prove completeness. An inconsistent page is never admitted. */
export async function readJourneyPages<T>(read: (offset: number) => Promise<{ items: T[]; total: number }>, maxPages = 100) {
  const items: T[] = []
  const ids = new Set<unknown>()
  let expectedTotal: number | undefined
  for (let page = 0; page < maxPages; page++) {
    const result = await read(items.length)
    if (!Number.isSafeInteger(result.total) || result.total < 0 || (expectedTotal !== undefined && expectedTotal !== result.total)) return { items, complete: false }
    expectedTotal = result.total
    const pageIds = new Set<unknown>()
    for (const item of result.items) {
      const id = (item as { id?: unknown } | null)?.id
      if ((typeof id !== 'number' && typeof id !== 'string') || ids.has(id) || pageIds.has(id)) return { items, complete: false }
      pageIds.add(id)
    }
    if (items.length + result.items.length > expectedTotal) return { items, complete: false }
    for (const id of pageIds) ids.add(id)
    items.push(...result.items)
    if (items.length === expectedTotal) return { items, complete: true }
    if (!result.items.length) break
  }
  return { items, complete: false }
}
