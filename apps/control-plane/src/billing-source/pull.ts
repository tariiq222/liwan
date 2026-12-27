import type { Pool } from 'pg'
import { transaction } from '../db.js'
import { subscriptionSnapshotSchema } from '../events/catalogue.js'
import { logCode } from '../log-text.js'
import { SourceError, type PullQuery, type SourceClient } from './client.js'
import { openIssue, resolveIssue } from './issues.js'
import type { BillingSourceContext, Queryable } from './mapping.js'
import { applySnapshot } from './snapshot-store.js'

// The reconciliation passes over the Liwan instance (README section 8). Two feeds share one pass: the subscriptions (here) and the paid invoices
// (paid-invoices.ts). Each feed has its own lock, state row, cursor, failure count and issues. A pass is successful only when every item of every
// page parsed and was applied or was a no-op; only then does its cursor move. The subscriptions feed's success is also the watermark.

export type PullFeed = 'subscriptions' | 'invoices'

// Two-int session advisory lock (class, object per feed): the next free class after USAGE_LOCK_CLASS 1397969235 and AI_PROVIDER_SAVE_LOCK 1397969236.
const PULL_LOCK_CLASS = 1397969237
const PULL_LOCK_OBJECT: Record<PullFeed, number> = { subscriptions: 1, invoices: 2 }
/** The subject of a feed's own issues (`pull_failing`, `pull_item_invalid`), so one feed never opens or resolves the other's. */
export const PULL_ISSUE_SUBJECT: Record<PullFeed, string> = { subscriptions: 'pull', invoices: 'pull:invoices' }
export const PULL_PAGE_SIZE = 200
/** Odoo's `write_date` is the start of its transaction: a late commit can land below a cursor already passed. The overlap catches it. */
const OVERLAP_MS = 10 * 60_000
const EPOCH = '1970-01-01T00:00:00.000Z'
/** A row an event stored and no pull returned for this many pull intervals is stuck: the walk also reaches back to its `updated_at`. */
const STUCK_AFTER_INTERVALS = 2
/** A row held longer than this is not searched for any more: a snapshot the source no longer returns would drag every pass back to it. */
const STUCK_MAX_AGE_MS = 7 * 86_400_000

export type PullResult =
  | { state: 'locked' }
  | { state: 'ok'; items: number; stored: number }
  | { state: 'failed'; errorClass: string; consecutiveFailures: number }

/** What differs between the feeds; the lock, the paging, the cursor, the failure count and the issues are the pass's. */
export type FeedSource = {
  feed: PullFeed
  /** Where the walk starts, from the cursor of the last successful pass (null before the first one). */
  walkStart(cursor: string | null): Promise<string>
  pullPage(query: PullQuery): Promise<{ items: unknown[] }>
  /** Where a raw item stands in the keyset; undefined when that cannot be read. */
  position(raw: unknown): { at: string; id: number } | undefined
  /** Applies one raw item in its own transaction. `invalid`: it fails the schema and nothing was written. */
  apply(raw: unknown, passStartedAt: Date): Promise<'stored' | 'unchanged' | 'invalid'>
}

/** The database-clock start of the last successful pass over the subscriptions: every change to them before it has been seen. Null before the first one. */
export async function lastPullSuccessStartedAt(client: Queryable): Promise<Date | null> {
  const row = (await client.query("SELECT last_success_started_at FROM billing_source_pull_state WHERE feed='subscriptions'")).rows[0]
  return row?.last_success_started_at ?? null
}

/** A pass that stopped for a reason it can name: a fixed class, never a message. */
class PassFailed extends Error {
  constructor(readonly errorClass: string) { super(errorClass) }
}

export type PassControl = { signal?: AbortSignal; log?: (message: string) => void }
type PassStart = { cursor_at: string | null; started_at: Date }
type Totals = { items: number; stored: number; invalid: number; failed: number; lastAt: string | undefined }

/** One pass over a feed, single flight across processes. */
export async function runFeedPass(pool: Pool, source: FeedSource, control: PassControl): Promise<PullResult> {
  const key = [PULL_LOCK_CLASS, PULL_LOCK_OBJECT[source.feed]]
  const lock = await pool.connect()
  try {
    if (!(await lock.query('SELECT pg_try_advisory_lock($1,$2) AS locked', key)).rows[0].locked) return { state: 'locked' }
    try { return await pass(pool, source, control) } finally { await lock.query('SELECT pg_advisory_unlock($1,$2)', key) }
  } finally { lock.release() }
}

async function pass(pool: Pool, source: FeedSource, control: PassControl): Promise<PullResult> {
  const { feed } = source
  // The watermark candidate is read before the first request, from the database clock like every stored_at it is compared with.
  const started = (await pool.query(`UPDATE billing_source_pull_state SET last_attempt_at=clock_timestamp() WHERE feed=$1
    RETURNING cursor_at, last_attempt_at AS started_at`, [feed])).rows[0] as PassStart
  const totals: Totals = { items: 0, stored: 0, invalid: 0, failed: 0, lastAt: undefined }
  try {
    await pages(source, control, started, totals)
    if (totals.invalid) {
      await openIssue(pool, { kind: 'pull_item_invalid', subject: PULL_ISSUE_SUBJECT[feed], detail: { count: totals.invalid } })
      throw new PassFailed('item_invalid')
    }
    // Every item was tried before the pass fails, so one bad item does not hide the others; neither cursor nor watermark moves.
    if (totals.failed) throw new PassFailed('apply_failed')
  } catch (error) {
    const known = error instanceof SourceError ? error.code : error instanceof PassFailed ? error.errorClass : undefined
    const errorClass = known ?? 'apply_failed'
    // A pass cut short by a shutdown is not a failure of the source.
    if (errorClass === 'stopped') return { state: 'failed', errorClass, consecutiveFailures: 0 }
    control.log?.(`billing source pull of ${feed} failed: ${errorClass}${known ? '' : ` (${logCode(error)})`}`)
    const row = (await pool.query(`UPDATE billing_source_pull_state SET consecutive_failures=consecutive_failures+1, last_error=$2 WHERE feed=$1
      RETURNING consecutive_failures`, [feed, errorClass])).rows[0]
    return { state: 'failed', errorClass, consecutiveFailures: row.consecutive_failures }
  }
  await transaction(pool, async client => {
    // No other pass of this feed runs while this one holds the lock, so last_attempt_at is still this pass's start, to the microsecond.
    await client.query(`UPDATE billing_source_pull_state SET cursor_at=COALESCE($2,cursor_at), last_success_started_at=last_attempt_at,
      last_success_at=clock_timestamp(), consecutive_failures=0, last_error=NULL WHERE feed=$1`, [feed, forwardOnly(started.cursor_at, totals.lastAt)])
    await resolveIssue(client, 'pull_item_invalid', PULL_ISSUE_SUBJECT[feed])
  })
  return { state: 'ok', items: totals.items, stored: totals.stored }
}

/** A walk starts before the cursor and can end before it; the cursor never goes back. */
const forwardOnly = (cursor: string | null, last: string | undefined): string | null =>
  last !== undefined && (!cursor || Date.parse(last) >= Date.parse(cursor)) ? last : null

/** Walks the keyset pages from the start the feed names, applying each item. An item that fails the schema or its apply is counted and the walk goes on. */
async function pages(source: FeedSource, control: PassControl, started: PassStart, totals: Totals): Promise<void> {
  let updatedSince = await source.walkStart(started.cursor_at)
  let afterId = 0
  for (;;) {
    if (control.signal?.aborted) throw new PassFailed('stopped')
    const page = await source.pullPage({ updatedSince, afterId, limit: PULL_PAGE_SIZE })
    for (const raw of page.items) {
      totals.items++
      try {
        const outcome = await source.apply(raw, started.started_at)
        if (outcome === 'invalid') totals.invalid++
        else if (outcome === 'stored') totals.stored++
      } catch (error) {
        totals.failed++
        // The error class only: its message may quote the payload.
        control.log?.(`billing source pull of ${source.feed} could not apply item ${source.position(raw)?.id}: ${logCode(error)}`)
      }
    }
    if (!page.items.length) return
    // The next page continues after the last row even when it could not be parsed; without a readable position the walk cannot go on.
    const last = source.position(page.items.at(-1))
    if (!last) throw new SourceError('invalid_body')
    updatedSince = last.at
    afterId = last.id
    totals.lastAt = last.at
    if (page.items.length < PULL_PAGE_SIZE) return
  }
}

type SubscriptionPassDeps = PassControl & { client: SourceClient; ctx: BillingSourceContext; pullIntervalMs: number }

/** One pass over the subscriptions of the instance. */
export const runPullPass = (pool: Pool, deps: SubscriptionPassDeps): Promise<PullResult> => runFeedPass(pool, {
  feed: 'subscriptions',
  walkStart: cursor => subscriptionsStart(pool, deps.pullIntervalMs, cursor),
  pullPage: query => deps.client.pullPage(query),
  position: subscriptionPosition,
  apply: (raw, passStartedAt) => applySubscription(pool, deps.ctx, raw, passStartedAt),
}, deps)

function subscriptionPosition(raw: unknown): { at: string; id: number } | undefined {
  const { id, updated_at } = (raw ?? {}) as { id?: unknown; updated_at?: unknown }
  return typeof updated_at === 'string' && Number.isSafeInteger(id) && (id as number) >= 1 ? { at: updated_at, id: id as number } : undefined
}

async function applySubscription(pool: Pool, ctx: BillingSourceContext, raw: unknown, passStartedAt: Date): Promise<'stored' | 'unchanged' | 'invalid'> {
  const parsed = subscriptionSnapshotSchema.safeParse(raw)
  if (!parsed.success) return 'invalid'
  const snapshot = parsed.data
  const outcome = await transaction(pool, client => applySnapshot(client, snapshot, 'pull', ctx))
  if (outcome === 'older') await flagRegression(pool, snapshot.id, passStartedAt)
  if (outcome !== 'stored') return 'unchanged'
  await resolveIssue(pool, 'revision_regressed', `subscription:${snapshot.id}`)
  return 'stored'
}

/**
 * Where the walk starts: the overlap before the cursor, or earlier when a stuck row needs it. A row an event stored with an
 * `updated_at` older than the cursor minus the overlap is never returned by the cursor walk, so a restrictive change on it would
 * wait for a confirmation that cannot come. Such rows (suspended or ended, not seen at their revision, stored more than two
 * pull intervals and less than seven days ago, whatever their hold) pull the start back to the oldest of them minus the overlap.
 */
async function subscriptionsStart(pool: Pool, pullIntervalMs: number, cursor: string | null): Promise<string> {
  if (!cursor) return EPOCH
  const stuck = (await pool.query(`SELECT min((snapshot->>'updated_at')::timestamptz) AS oldest FROM billing_source_subscriptions
    WHERE status IN ('suspended','ended') AND pull_seen_revision IS DISTINCT FROM revision
      AND stored_at < clock_timestamp() - $1 * interval '1 millisecond' AND stored_at > clock_timestamp() - $2 * interval '1 millisecond'`,
  [STUCK_AFTER_INTERVALS * pullIntervalMs, STUCK_MAX_AGE_MS])).rows[0].oldest as Date | null
  return new Date(Math.min(Date.parse(cursor), stuck?.getTime() ?? Infinity) - OVERLAP_MS).toISOString()
}

/** An older revision than the stored one is the source going backwards (a restore of the Liwan instance) only when the stored one was
 * there before this pass began; a snapshot an event stored meanwhile is the ordinary race. */
async function flagRegression(pool: Pool, subscriptionId: number, passStartedAt: Date): Promise<void> {
  const regressed = (await pool.query('SELECT 1 FROM billing_source_subscriptions WHERE subscription_id=$1 AND stored_at < $2', [subscriptionId, passStartedAt])).rowCount
  if (regressed) await openIssue(pool, { kind: 'revision_regressed', subject: `subscription:${subscriptionId}` })
}
