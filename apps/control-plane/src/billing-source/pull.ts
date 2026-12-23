import type { Pool } from 'pg'
import { transaction } from '../db.js'
import { subscriptionSnapshotSchema, type SubscriptionSnapshot } from '../events/catalogue.js'
import { SourceError, type SourceClient } from './client.js'
import { openIssue, resolveIssue } from './issues.js'
import type { BillingSourceContext, Queryable } from './mapping.js'
import { applySnapshot } from './snapshot-store.js'

// One reconciliation pass over the Liwan instance (README section 8). A pass is successful only when every item of every page parsed and
// was applied or was a no-op; only then do the cursor and the watermark move, and only the watermark lets a suspension or an end apply.

// Two-int session advisory lock (class, object): the next free class after USAGE_LOCK_CLASS 1397969235 and AI_PROVIDER_SAVE_LOCK 1397969236.
const PULL_LOCK_CLASS = 1397969237
const PULL_LOCK_OBJECT = 1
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

/** The database-clock start of the last successful pass: every change to the source before it has been seen. Null before the first one. */
export async function lastPullSuccessStartedAt(client: Queryable): Promise<Date | null> {
  const row = (await client.query('SELECT last_success_started_at FROM billing_source_pull_state')).rows[0]
  return row?.last_success_started_at ?? null
}

/** A pass that stopped for a reason it can name: a fixed class, never a message. */
class PassFailed extends Error {
  constructor(readonly errorClass: string) { super(errorClass) }
}

type PassStart = { cursor_updated_at: string | null; started_at: Date }
type PassDeps = { client: SourceClient; ctx: BillingSourceContext; pullIntervalMs: number; signal?: AbortSignal; log?: (message: string, error?: unknown) => void }
type Totals = { items: number; stored: number; invalid: number; failed: number; lastUpdatedAt: string | undefined }

export async function runPullPass(pool: Pool, deps: PassDeps): Promise<PullResult> {
  const lock = await pool.connect()
  try {
    if (!(await lock.query('SELECT pg_try_advisory_lock($1,$2) AS locked', [PULL_LOCK_CLASS, PULL_LOCK_OBJECT])).rows[0].locked) return { state: 'locked' }
    try { return await pass(pool, deps) } finally { await lock.query('SELECT pg_advisory_unlock($1,$2)', [PULL_LOCK_CLASS, PULL_LOCK_OBJECT]) }
  } finally { lock.release() }
}

async function pass(pool: Pool, deps: PassDeps): Promise<PullResult> {
  // The watermark candidate is read before the first request, from the database clock like every stored_at it is compared with.
  const started = (await pool.query(`UPDATE billing_source_pull_state SET last_attempt_at=clock_timestamp()
    RETURNING cursor_updated_at, last_attempt_at AS started_at`)).rows[0] as PassStart
  const totals: Totals = { items: 0, stored: 0, invalid: 0, failed: 0, lastUpdatedAt: undefined }
  try {
    await pages(pool, deps, started, totals)
    if (totals.invalid) {
      await openIssue(pool, { kind: 'pull_item_invalid', subject: 'pull', detail: { count: totals.invalid } })
      throw new PassFailed('item_invalid')
    }
    // Every item was tried before the pass fails, so one bad item does not hide the others; neither cursor nor watermark moves.
    if (totals.failed) throw new PassFailed('apply_failed')
  } catch (error) {
    const errorClass = error instanceof SourceError ? error.code : error instanceof PassFailed ? error.errorClass : 'apply_failed'
    // A pass cut short by a shutdown is not a failure of the source.
    if (errorClass === 'stopped') return { state: 'failed', errorClass, consecutiveFailures: 0 }
    deps.log?.(`billing source pull failed: ${errorClass}`, error instanceof SourceError || error instanceof PassFailed ? undefined : error)
    const row = (await pool.query(`UPDATE billing_source_pull_state SET consecutive_failures=consecutive_failures+1, last_error=$1
      RETURNING consecutive_failures`, [errorClass])).rows[0]
    return { state: 'failed', errorClass, consecutiveFailures: row.consecutive_failures }
  }
  await transaction(pool, async client => {
    // No other pass runs while this one holds the lock, so last_attempt_at is still this pass's start, to the microsecond.
    await client.query(`UPDATE billing_source_pull_state SET cursor_updated_at=COALESCE($1,cursor_updated_at), last_success_started_at=last_attempt_at,
      last_success_at=clock_timestamp(), consecutive_failures=0, last_error=NULL`, [forwardOnly(started.cursor_updated_at, totals.lastUpdatedAt)])
    await resolveIssue(client, 'pull_item_invalid', 'pull')
  })
  return { state: 'ok', items: totals.items, stored: totals.stored }
}

/** A walk that started before the cursor (for a stuck row) can end before it; the cursor never goes back. */
const forwardOnly = (cursor: string | null, last: string | undefined): string | null =>
  last !== undefined && (!cursor || Date.parse(last) >= Date.parse(cursor)) ? last : null

/** One item in its own transaction. A failure is counted and logged by its error class only (never its message, which may quote the payload). */
async function applyItem(pool: Pool, deps: PassDeps, snapshot: SubscriptionSnapshot, totals: Totals): Promise<'stored' | 'unchanged' | 'older' | 'failed'> {
  try {
    return await transaction(pool, client => applySnapshot(client, snapshot, 'pull', deps.ctx))
  } catch (error) {
    totals.failed++
    deps.log?.(`billing source pull could not apply subscription ${snapshot.id}: ${(error as { name?: unknown } | null)?.name ?? 'Error'}`)
    return 'failed'
  }
}

/**
 * Where the walk starts: the overlap before the cursor, or earlier when a stuck row needs it. A row an event stored with an
 * `updated_at` older than the cursor minus the overlap is never returned by the cursor walk, so a restrictive change on it would
 * wait for a confirmation that cannot come. Such rows (suspended or ended, not seen at their revision, stored more than two
 * pull intervals and less than seven days ago, whatever their hold) pull the start back to the oldest of them minus the overlap.
 */
async function walkStart(pool: Pool, deps: PassDeps, cursor: string | null): Promise<string> {
  if (!cursor) return EPOCH
  const stuck = (await pool.query(`SELECT min((snapshot->>'updated_at')::timestamptz) AS oldest FROM billing_source_subscriptions
    WHERE status IN ('suspended','ended') AND pull_seen_revision IS DISTINCT FROM revision
      AND stored_at < clock_timestamp() - $1 * interval '1 millisecond' AND stored_at > clock_timestamp() - $2 * interval '1 millisecond'`,
  [STUCK_AFTER_INTERVALS * deps.pullIntervalMs, STUCK_MAX_AGE_MS])).rows[0].oldest as Date | null
  return new Date(Math.min(Date.parse(cursor), stuck?.getTime() ?? Infinity) - OVERLAP_MS).toISOString()
}

/** Walks the keyset pages from the cursor, applying each item in its own transaction. An item that fails the schema is counted and the walk goes on. */
async function pages(pool: Pool, deps: PassDeps, started: PassStart, totals: Totals): Promise<void> {
  let updatedSince = await walkStart(pool, deps, started.cursor_updated_at)
  let afterId = 0
  for (;;) {
    if (deps.signal?.aborted) throw new PassFailed('stopped')
    const page = await deps.client.pullPage({ updatedSince, afterId, limit: PULL_PAGE_SIZE })
    for (const raw of page.items) {
      totals.items++
      const parsed = subscriptionSnapshotSchema.safeParse(raw)
      if (!parsed.success) { totals.invalid++; continue }
      const snapshot = parsed.data
      const outcome = await applyItem(pool, deps, snapshot, totals)
      if (outcome === 'failed') continue
      if (outcome === 'stored') {
        totals.stored++
        await resolveIssue(pool, 'revision_regressed', `subscription:${snapshot.id}`)
      } else if (outcome === 'older') await flagRegression(pool, snapshot.id, started.started_at)
    }
    const last = page.items.at(-1) as { id?: unknown; updated_at?: unknown } | undefined
    if (last === undefined) return
    // The next page continues after the last row even when it could not be parsed; without a readable position the walk cannot go on.
    if (typeof last.updated_at !== 'string' || !Number.isSafeInteger(last.id) || (last.id as number) < 1) throw new SourceError('invalid_body')
    updatedSince = last.updated_at
    afterId = last.id as number
    totals.lastUpdatedAt = last.updated_at
    if (page.items.length < PULL_PAGE_SIZE) return
  }
}

/** An older revision than the stored one is the source going backwards (a restore of the Liwan instance) only when the stored one was
 * there before this pass began; a snapshot an event stored meanwhile is the ordinary race. */
async function flagRegression(pool: Pool, subscriptionId: number, passStartedAt: Date): Promise<void> {
  const regressed = (await pool.query('SELECT 1 FROM billing_source_subscriptions WHERE subscription_id=$1 AND stored_at < $2', [subscriptionId, passStartedAt])).rowCount
  if (regressed) await openIssue(pool, { kind: 'revision_regressed', subject: `subscription:${subscriptionId}` })
}
