import type { Pool } from 'pg'
import type { MailAdapter } from './mail-adapter.js'
import { sendMail, type MailContent } from './mail-layout.js'
import { completeOutbox, enqueueOutbox, failOutbox, leaseOutboxRow, releaseOutbox } from './outbox.js'
import { logText } from '../log-text.js'

/** A first workspace not delivered this long after its order, or its founding, was created is late: the customer is told once. */
export const WORKSPACE_DELAY_MINUTES = 10
export const WORKSPACE_DELAY_MS = WORKSPACE_DELAY_MINUTES * 60_000
/** The resolution window the delay notice promises; the vendor sees the same order as a stalled activation in attention. */
export const WORKSPACE_RESOLUTION_WINDOW = { ar: 'خلال يوم عمل', en: 'within one business day' } as const

/**
 * One email per customer when the first workspace is still not delivered WORKSPACE_DELAY_MINUTES after the order was created. A terminal provisioning failure is covered by the same row (it does not depend on the order state). Recovery retries
 * stay silent; the customer's administrator is invited by email once the workspace is delivered. A workspace a Liwan subscription founds has no
 * order: it is late by the same measure from the creation of its onboarding, unless that subscription is suspended or has ended. A row that failed or was
 * interrupted is retried on the next run, a completed row is never sent again, and a row is sent by the one worker that leases it.
 */
export async function sendWorkspaceDelayNotices(pool: Pool, input: { now: Date; mail: MailAdapter; signal?: AbortSignal }): Promise<number> {
  const late = (await pool.query(`SELECT customer_id,admin_login FROM (
      SELECT c.id AS customer_id,c.admin_login,o.created_at,o.id FROM orders o
      JOIN subscriptions s ON s.id=o.subscription_id JOIN customers c ON c.id=o.customer_id
      WHERE o.kind='new' AND o.payment_state='not_required' AND NOT o.cancelled AND s.applied_revision_id IS NULL
      UNION ALL
      SELECT c.id,b.admin_login,b.created_at,b.request_id FROM shared_onboardings b
      JOIN customers c ON c.tenant_id=b.control_tenant_id JOIN entitlement_state e ON e.control_tenant_id=b.control_tenant_id
      JOIN billing_source_subscriptions s ON s.control_tenant_id=b.control_tenant_id
      WHERE b.founding_sha256 IS NOT NULL AND e.applied_release_id IS NULL AND s.status NOT IN ('suspended','ended')
    ) undelivered
    WHERE admin_login IS NOT NULL AND created_at <= $1::timestamptz - make_interval(mins => $2::int) ORDER BY created_at,id`,
  [input.now, WORKSPACE_DELAY_MINUTES])).rows
  let sent = 0
  for (const row of late) {
    if (input.signal?.aborted) return sent
    try { sent += await noticeOf(pool, row, input) }
    catch (error) { console.error('[workspace-delay-notice] customer %s skipped: %s', row.customer_id, logText(error instanceof Error ? error : 'error')) }
  }
  return sent
}

/** The customer is told the workspace is late and that the invitation to set a password follows once it is ready. */
export function workspaceDelayContent(): MailContent {
  return { title: { ar: 'مساحة عملك تحتاج وقتًا أطول', en: 'Your workspace is taking longer' }, tag: { ar: 'مساحة العمل', en: 'Workspace' },
    blocks: [
      { type: 'p', ar: `تجهيز مساحة عملك يستغرق أكثر من المتوقع. فريقنا يعمل عليها الآن ونتوقع حل المشكلة ${WORKSPACE_RESOLUTION_WINDOW.ar}. لا تحتاج إلى أي إجراء الآن.`,
        en: `Setting up your workspace is taking longer than expected. Our team is working on it and we expect to resolve it ${WORKSPACE_RESOLUTION_WINDOW.en}. You do not need to do anything now.` },
      { type: 'p', ar: 'عندما تجهز المساحة سيصلك بريد دعوة لتعيين كلمة مرورك والدخول.',
        en: 'Once the workspace is ready you will receive an invitation email to set your password and sign in.' },
    ] }
}

async function noticeOf(pool: Pool, row: { customer_id: string; admin_login: string }, input: { mail: MailAdapter; signal?: AbortSignal }): Promise<number> {
  const dedupe = `workspace-delay:${row.customer_id}`
  const inserted = await enqueueOutbox(pool, { kind: 'workspace.delay_notice', aggregate_id: row.customer_id, dedupe_key: dedupe, payload: { customer_id: row.customer_id } })
  const existing = (await pool.query("SELECT id,status FROM commercial_outbox WHERE kind='workspace.delay_notice' AND aggregate_id=$1 AND dedupe_key=$2", [row.customer_id, dedupe])).rows[0]
  if (!inserted && (!existing || !['failed', 'pending'].includes(existing.status))) return 0
  if (!inserted && existing.status === 'failed') await pool.query("UPDATE commercial_outbox SET status='pending',processed_at=NULL,payload=payload-'error',next_attempt_at=now() WHERE id=$1 AND status='failed'", [existing.id])
  const leaseUntil = await leaseOutboxRow(pool, existing.id)
  if (!leaseUntil) return 0
  if (input.signal?.aborted) { await releaseOutbox(pool, existing.id, leaseUntil); return 0 }
  const content = workspaceDelayContent()
  try {
    await sendMail(input.mail, { to: row.admin_login, message_id: `workspace-delay-${row.customer_id}@liwan`, content })
    await completeOutbox(pool, existing.id)
  } catch (error) {
    await failOutbox(pool, existing.id, error instanceof Error ? error.message.slice(0, 200) : 'workspace_delay_notice_failed')
    return 0
  }
  return 1
}
