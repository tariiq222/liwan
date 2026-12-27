// The one place that turns bus events into reads. An event marks every query it matches stale at once; the read that
// follows is paced per query, so request volume depends on elapsed time and not on how many events arrive.
import { nextTick } from 'vue'
import type { Query, QueryClient, QueryFilters } from '@tanstack/vue-query'

/**
 * Minimum time between two bus-driven reads of a record the event names (an open thread, a task).
 * A session may send 5 requests a second and an office of 50 open tabs shares 3,000 requests a minute, 60 per tab.
 * One inbox event matches 7-8 active queries, so a read per event passes that share at one event a second. With
 * 5 seconds here and 15 below, two open records and six collections cost at most 24 + 24 = 48 reads a minute.
 */
export const BUS_RECORD_REFETCH_MS = 5_000

/** Minimum time between two bus-driven reads of everything else an event matches: lists, counts, summaries, aggregates. The budget is explained on `BUS_RECORD_REFETCH_MS`. */
export const BUS_COLLECTION_REFETCH_MS = 15_000

export interface BusRefetchPace {
  intervalMs: number
  /** Asked when a read is due. A refused read leaves the query stale for the caller's own reconciliation. */
  mayRead: () => boolean
}

interface PacedQuery {
  pace: BusRefetchPace
  /** An event arrived that no bus-driven read has followed yet. */
  pending: boolean
  awaitingRead: boolean
  /** Runs for one interval from the last bus-driven read start. */
  cooldown: ReturnType<typeof setTimeout> | null
}

// Holds a query only while it cools down or has a pending event, so idle and removed queries leave it on their own.
const pacedQueries = new Map<string, PacedQuery>()

/** Marks every matching query stale now, whatever its state, and reads the active ones at their own pace. */
export function invalidateFromBus(client: QueryClient, filters: QueryFilters, paceOf: (queryKey: readonly unknown[]) => BusRefetchPace): void {
  void client.invalidateQueries({ ...filters, refetchType: 'none' })
  for (const { queryHash, queryKey } of client.getQueryCache().findAll(filters)) {
    const paced: PacedQuery = pacedQueries.get(queryHash) ?? { pace: paceOf(queryKey), pending: false, awaitingRead: false, cooldown: null }
    paced.pending = true
    pacedQueries.set(queryHash, paced)
    advance(client, queryHash, paced)
  }
}

/** Cancels every scheduled read, for a session or query client that is going away. */
export function clearBusRefetches(): void {
  pacedQueries.forEach(drop)
}

function drop(paced: PacedQuery, queryHash: string): void {
  if (paced.cooldown) clearTimeout(paced.cooldown)
  pacedQueries.delete(queryHash)
}

function advance(client: QueryClient, queryHash: string, paced: PacedQuery): void {
  if (pacedQueries.get(queryHash) !== paced) return
  const query = client.getQueryCache().get(queryHash)
  if (!query) return drop(paced, queryHash)
  if (paced.pending) {
    const read = inFlightRead(query)
    if (read) return awaitRead(client, queryHash, paced, read)
    // The read that just settled may have taken its snapshot before the event, and its success cleared the flag.
    query.invalidate()
    if (!query.isActive() || !paced.pace.mayRead()) paced.pending = false
  }
  if (paced.cooldown) return
  if (paced.pending) startRead(client, queryHash, paced)
  else drop(paced, queryHash)
}

function inFlightRead(query: Query): Promise<unknown> | undefined {
  return query.state.fetchStatus === 'fetching' ? query.promise : undefined
}

function awaitRead(client: QueryClient, queryHash: string, paced: PacedQuery, read: Promise<unknown>): void {
  if (paced.awaitingRead) return
  paced.awaitingRead = true
  const resume = () => {
    paced.awaitingRead = false
    advance(client, queryHash, paced)
  }
  // A failed or cancelled read is reported by its own query; here only its end matters.
  void read.then(resume, resume)
}

function startRead(client: QueryClient, queryHash: string, paced: PacedQuery): void {
  paced.pending = false
  paced.cooldown = setTimeout(() => {
    paced.cooldown = null
    advance(client, queryHash, paced)
  }, paced.pace.intervalMs)
  // Like `invalidateQueries` of vue-query: a query key that changes in this tick settles before its reader runs.
  void nextTick(() => {
    if (pacedQueries.get(queryHash) !== paced) return
    void client.refetchQueries({ predicate: query => query.queryHash === queryHash, type: 'active' }, { cancelRefetch: false })
  })
}
