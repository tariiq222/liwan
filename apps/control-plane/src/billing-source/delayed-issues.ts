import type { Pool } from 'pg'
import { findEventGaps } from './event-gaps.js'
import { openIssue, resolveIssue, type IssueKind } from './issues.js'
import { PULL_ISSUE_SUBJECT, type PullFeed } from './pull.js'

// The issues that wait before they open (README sections 7 and 10): a hold, a held credit, a failing pull or write-back opens its
// issue only after `alertAfterMs`, a persistent event gap after 25 hours. For each kind one query lists every row the condition holds
// for and whether it is old enough; the due ones open, and an open issue whose condition no longer holds resolves.

type Detail = Record<string, string | number>
type Fact = { subject: string; due: boolean; detail: Detail }

/** These holds never open `subscription_held` here: `other_source` is the design, `unmapped_code`, `delivery_failed`, `founding_held` and
 * `founding_failed` have an issue of their own and `compile_refused` opens its issue (with the compiler's code) at once, in evaluate.ts. */
const HOLDS_WITHOUT_ALERT = ['other_source', 'unmapped_code', 'delivery_failed', 'compile_refused', 'founding_held', 'founding_failed']

async function sync(pool: Pool, kind: IssueKind, facts: Fact[]): Promise<void> {
  for (const fact of facts) if (fact.due) await openIssue(pool, { kind, subject: fact.subject, detail: fact.detail })
  const open = (await pool.query('SELECT subject FROM billing_source_issues WHERE kind=$1 AND resolved_at IS NULL', [kind])).rows as { subject: string }[]
  const holding = new Set(facts.map(fact => fact.subject))
  for (const { subject } of open) if (!holding.has(subject)) await resolveIssue(pool, kind, subject)
}

/** A feed that fails now and has not succeeded for the alert delay ($1, seconds). */
const PULL_DUE = 'consecutive_failures>0 AND (last_success_at IS NULL OR last_success_at < clock_timestamp() - make_interval(secs => $1))'

/** Each failing feed by itself: a success of one never resolves the other's issue. */
const pullFacts = async (pool: Pool, afterSeconds: number): Promise<Fact[]> =>
  (await pool.query(`SELECT feed, consecutive_failures, last_error, last_success_at, ${PULL_DUE} AS due
    FROM billing_source_pull_state WHERE consecutive_failures>0`, [afterSeconds])).rows
    .map(row => ({ subject: PULL_ISSUE_SUBJECT[row.feed as PullFeed], due: row.due, detail: { error: row.last_error ?? 'unknown', failures: row.consecutive_failures, since: row.last_success_at?.toISOString() ?? 'never' } }))

/** How many subscriptions passed their covered_until while the subscriptions feed could not confirm anything. */
const coverageFacts = async (pool: Pool, afterSeconds: number): Promise<Fact[]> =>
  (await pool.query(`SELECT count(*)::int AS uncovered FROM billing_source_pull_state p JOIN billing_source_subscriptions s
      ON s.control_tenant_id IS NOT NULL AND s.status <> 'ended' AND (s.snapshot->>'covered_until')::date <= (clock_timestamp() AT TIME ZONE 'UTC')::date
        AND (p.last_success_at IS NULL OR (s.snapshot->>'covered_until')::date >= (p.last_success_at AT TIME ZONE 'UTC')::date)
    WHERE p.feed='subscriptions' AND ${PULL_DUE} HAVING count(*)>0`, [afterSeconds])).rows
    .map(row => ({ subject: PULL_ISSUE_SUBJECT.subscriptions, due: true, detail: { count: row.uncovered } }))

const writebackFacts = async (pool: Pool, afterSeconds: number): Promise<Fact[]> =>
  (await pool.query(`SELECT subscription_id::text AS id, kind, last_error, attempts, reported_at < clock_timestamp() - make_interval(secs => $1) AS due
    FROM billing_source_writebacks WHERE acknowledged_at IS DISTINCT FROM reported_at AND last_error IS NOT NULL`, [afterSeconds])).rows
    .map(row => ({ subject: `subscription:${row.id}`, due: row.due, detail: { writeback: row.kind, error: row.last_error, attempts: row.attempts } }))

const holdFacts = async (pool: Pool, afterSeconds: number): Promise<Fact[]> =>
  (await pool.query(`SELECT subscription_id::text AS id, hold, held_since < clock_timestamp() - make_interval(secs => $1) AS due
    FROM billing_source_subscriptions WHERE hold IS NOT NULL`, [afterSeconds])).rows
    .map(row => ({ subject: `subscription:${row.id}`, due: row.due && !HOLDS_WITHOUT_ALERT.includes(row.hold), detail: { hold: row.hold } }))

const creditFacts = async (pool: Pool, afterSeconds: number): Promise<Fact[]> =>
  (await pool.query(`SELECT invoice_id::text AS invoice, line_no, cause, product_code, created_at < clock_timestamp() - make_interval(secs => $1) AS due
    FROM billing_source_pack_credits WHERE state='held'`, [afterSeconds])).rows
    .map(row => ({ subject: `invoice:${row.invoice}:${row.line_no}`, due: row.due, detail: { cause: row.cause, product_code: row.product_code } }))

const gapFacts = async (pool: Pool, now: Date): Promise<Fact[]> =>
  (await findEventGaps(pool, now)).map(gap => ({ subject: `sequence:${gap.from}-${gap.to}`, due: true, detail: { from: gap.from, to: gap.to } }))

/** One pass of the delayed issues, in a fixed order; the first failing query stops it and the next pass starts again. */
export async function syncDelayedIssues(pool: Pool, input: { alertAfterMs: number; now: Date }): Promise<void> {
  const afterSeconds = input.alertAfterMs / 1000
  await sync(pool, 'pull_failing', await pullFacts(pool, afterSeconds))
  await sync(pool, 'coverage_unknown', await coverageFacts(pool, afterSeconds))
  await sync(pool, 'writeback_failing', await writebackFacts(pool, afterSeconds))
  await sync(pool, 'subscription_held', await holdFacts(pool, afterSeconds))
  await sync(pool, 'credit_held', await creditFacts(pool, afterSeconds))
  await sync(pool, 'event_gap', await gapFacts(pool, input.now))
}
