import type { Pool } from 'pg'
import type { MailAdapter } from './mail-adapter.js'
import { sendMail, type MailContent } from './mail-layout.js'
import { completeOutbox, enqueueOutbox, failOutbox, leaseOutboxRow, releaseOutbox } from './outbox.js'
import { logText } from '../log-text.js'

/** A first workspace not delivered this long after sign-up is late: the customer is told once, and the trial clock starts at the administrator's first sign-in. */
export const WORKSPACE_DELAY_MINUTES = 10
export const WORKSPACE_DELAY_MS = WORKSPACE_DELAY_MINUTES * 60_000
/** The resolution window the delay notice promises; the vendor sees the same order as a stalled activation in attention. */
export const WORKSPACE_RESOLUTION_WINDOW = { ar: 'خلال يوم عمل', en: 'within one business day' } as const

/**
 * One email per customer when the first workspace is still not delivered WORKSPACE_DELAY_MINUTES after sign-up. A terminal provisioning failure is covered by the same row (it does not depend on the order state). Recovery retries
 * stay silent; a team-created company is invited by email once its workspace is delivered, a self-signup founder
 * takes its handoff link from the signup status page. A row that failed or was interrupted is retried on the next
 * run, a completed row is never sent again, and a row is sent by the one worker that leases it.
 */
export async function sendWorkspaceDelayNotices(pool: Pool, input: { now: Date; mail: MailAdapter; signal?: AbortSignal }): Promise<number> {
  const late = (await pool.query(`SELECT c.id AS customer_id,c.admin_login,t.company_domain FROM orders o
    JOIN subscriptions s ON s.id=o.subscription_id JOIN customers c ON c.id=o.customer_id
    LEFT JOIN public_signup_trials t ON t.customer_id=c.id
    WHERE o.kind='new' AND o.payment_state='not_required' AND NOT o.cancelled AND s.applied_revision_id IS NULL
      AND c.admin_login IS NOT NULL AND o.created_at <= $1::timestamptz - make_interval(mins => $2::int) ORDER BY o.created_at,o.id`,
  [input.now, WORKSPACE_DELAY_MINUTES])).rows
  let sent = 0
  for (const row of late) {
    if (input.signal?.aborted) return sent
    try { sent += await noticeOf(pool, row, input) }
    catch (error) { console.error('[workspace-delay-notice] customer %s skipped: %s', row.customer_id, logText(error instanceof Error ? error : 'error')) }
  }
  return sent
}

/** No invitation is promised: the founder signs in on the workspace domain itself with "forgot password" once it is ready. */
export function workspaceDelayContent(companyDomain: string | null): MailContent {
  return { title: { ar: 'مساحة عملك تحتاج وقتًا أطول', en: 'Your workspace is taking longer' }, tag: { ar: 'مساحة العمل', en: 'Workspace' },
    blocks: [
      { type: 'p', ar: `تجهيز مساحة عملك يستغرق أكثر من المتوقع. فريقنا يعمل عليها الآن ونتوقع حل المشكلة ${WORKSPACE_RESOLUTION_WINDOW.ar}. لا تحتاج إلى أي إجراء الآن.`,
        en: `Setting up your workspace is taking longer than expected. Our team is working on it and we expect to resolve it ${WORKSPACE_RESOLUTION_WINDOW.en}. You do not need to do anything now.` },
      { type: 'p', ar: `عندما تجهز المساحة${companyDomain ? ` على ${companyDomain}` : ''}، افتح صفحة الدخول واختر «نسيت كلمة المرور» لتعيين كلمة مرورك.`,
        en: `Once the workspace${companyDomain ? ` at ${companyDomain}` : ''} is ready, open its sign-in page and choose "Forgot password" to set your password.` },
      { type: 'note', ar: 'تبدأ مدة التجربة عند أول دخول لك إلى المساحة.', en: 'Your trial starts when you first sign in to it.' },
    ] }
}

async function noticeOf(pool: Pool, row: { customer_id: string; admin_login: string; company_domain: string | null }, input: { mail: MailAdapter; signal?: AbortSignal }): Promise<number> {
  const dedupe = `workspace-delay:${row.customer_id}`
  const inserted = await enqueueOutbox(pool, { kind: 'workspace.delay_notice', aggregate_id: row.customer_id, dedupe_key: dedupe, payload: { customer_id: row.customer_id } })
  const existing = (await pool.query("SELECT id,status FROM commercial_outbox WHERE kind='workspace.delay_notice' AND aggregate_id=$1 AND dedupe_key=$2", [row.customer_id, dedupe])).rows[0]
  if (!inserted && (!existing || !['failed', 'pending'].includes(existing.status))) return 0
  if (!inserted && existing.status === 'failed') await pool.query("UPDATE commercial_outbox SET status='pending',processed_at=NULL,payload=payload-'error',next_attempt_at=now() WHERE id=$1 AND status='failed'", [existing.id])
  const leaseUntil = await leaseOutboxRow(pool, existing.id)
  if (!leaseUntil) return 0
  if (input.signal?.aborted) { await releaseOutbox(pool, existing.id, leaseUntil); return 0 }
  const content = workspaceDelayContent(row.company_domain)
  try {
    await sendMail(input.mail, { to: row.admin_login, message_id: `workspace-delay-${row.customer_id}@liwan`, content })
    await completeOutbox(pool, existing.id)
  } catch (error) {
    await failOutbox(pool, existing.id, error instanceof Error ? error.message.slice(0, 200) : 'workspace_delay_notice_failed')
    return 0
  }
  return 1
}
