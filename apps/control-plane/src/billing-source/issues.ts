import { randomUUID } from 'node:crypto'
import type { Queryable } from './mapping.js'

export const ISSUE_KINDS = ['unmapped_code', 'subscription_held', 'pull_failing', 'pull_item_invalid', 'writeback_failing', 'credit_held',
  'credit_refused', 'revision_conflict', 'revision_regressed', 'ended_reopen_refused', 'activation_lapsed', 'delivery_failed',
  'coverage_unknown', 'event_gap', 'invoice_conflict', 'founding_held', 'founding_failed', 'founding_skipped', 'founding_changed'] as const
export type IssueKind = typeof ISSUE_KINDS[number]

/** Resolved issues are kept this long, then pruned. */
const RESOLVED_KEPT_DAYS = 90

/**
 * Opens the one open issue of this kind and subject, or refreshes its detail when it is already open. The detail holds codes,
 * counts and fixed error classes only: never a key, a token, a URL or a body.
 */
export async function openIssue(client: Queryable, issue: { kind: IssueKind; subject: string; detail?: Record<string, string | number> }): Promise<void> {
  await client.query(`INSERT INTO billing_source_issues(id,kind,subject,detail) VALUES($1,$2,$3,$4)
    ON CONFLICT (kind,subject) WHERE resolved_at IS NULL DO UPDATE SET detail=EXCLUDED.detail`,
  [randomUUID(), issue.kind, issue.subject, JSON.stringify(issue.detail ?? {})])
}

/** Closes the open issue of this kind and subject; nothing happens when none is open. */
export async function resolveIssue(client: Queryable, kind: IssueKind, subject: string): Promise<void> {
  await client.query('UPDATE billing_source_issues SET resolved_at=now() WHERE kind=$1 AND subject=$2 AND resolved_at IS NULL', [kind, subject])
}

/** Deletes the issues resolved more than 90 days before `now`; returns how many. */
export async function pruneIssues(client: Queryable, now: Date): Promise<number> {
  const pruned = await client.query(`DELETE FROM billing_source_issues WHERE resolved_at IS NOT NULL AND resolved_at < $1::timestamptz - make_interval(days => $2)`, [now, RESOLVED_KEPT_DAYS])
  return pruned.rowCount ?? 0
}
