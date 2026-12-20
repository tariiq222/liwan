import type { Pool } from 'pg'
import type { MailAdapter } from './mail-adapter.js'
import { sendMail, type MailContent } from './mail-layout.js'
import { completeOutbox, enqueueOutbox, failOutbox, leaseOutboxRow, releaseOutbox } from './outbox.js'
import { logText } from '../log-text.js'
import { OPENING_WARNING_HOURS, openingEndsSql, openingFromSql, refundAtSql } from './opening-window.js'
import { riyadhDate } from '@liwan/commercial-contracts'

/** A first workspace, or the one a customer returns to, not delivered this long after the order was created is late: the customer is told once. */
export const WORKSPACE_DELAY_MINUTES = 10
export const WORKSPACE_DELAY_MS = WORKSPACE_DELAY_MINUTES * 60_000
/** The resolution window the delay notice promises; the vendor sees the same order as a stalled activation in attention. */
export const WORKSPACE_RESOLUTION_WINDOW = { ar: 'خلال يوم عمل', en: 'within one business day' } as const

/**
 * One email per order that opens a workspace (a first one or a return, paid or at no cost) when it is still not delivered WORKSPACE_DELAY_MINUTES after it
 * was placed, or paid. A terminal provisioning failure is covered by the same row (it does not depend on the order state). A paid one gets a second email
 * a day after its payment, with the day its money goes back if the setup has not finished and nothing stands in the way of the refund, or, when its window
 * closes with no refund coming, that the team will contact it. Recovery retries stay silent; the customer's administrator is
 * invited by email once the workspace is delivered. A row that failed or was interrupted is retried on the next run, a completed row is never sent again,
 * and a row is sent by the one worker that leases it.
 */
export async function sendWorkspaceDelayNotices(pool: Pool, input: { now: Date; mail: MailAdapter; signal?: AbortSignal }): Promise<number> {
  const late = (await pool.query(`SELECT o.id AS order_id,c.id AS customer_id,c.admin_login,s.restarted_at IS NOT NULL OR o.expected_applied_revision_id IS NOT NULL AS returning,
      o.payment_state='paid' AS paid,COALESCE(${openingFromSql('o')},o.created_at) AS since,${refundAtSql('o')} AS refund_at,${openingEndsSql('o')} AS window_ends_at FROM orders o
    JOIN subscriptions s ON s.id=o.subscription_id JOIN customers c ON c.id=o.customer_id
    WHERE o.kind='new' AND o.payment_state IN ('paid','not_required') AND NOT o.cancelled AND o.fulfillment_state<>'applied' AND o.target_revision_id=s.target_revision_id
      AND c.admin_login IS NOT NULL AND COALESCE(${openingFromSql('o')},o.created_at) <= $1::timestamptz - make_interval(mins => $2::int) ORDER BY o.created_at,o.id`,
  [input.now, WORKSPACE_DELAY_MINUTES])).rows
  let sent = 0
  for (const row of late) {
    if (input.signal?.aborted) return sent
    try {
      sent += await noticeOf(pool, row, `workspace-delay:${row.order_id}`, workspaceDelayContent(row), input)
      const refundAt = row.refund_at && new Date(row.refund_at)
      if (refundAt && refundAt > input.now && input.now.getTime() - new Date(row.since).getTime() >= OPENING_WARNING_HOURS * 3_600_000)
        sent += await noticeOf(pool, row, `workspace-refund-day:${row.order_id}`, refundDayContent(riyadhDate(refundAt)), input)
      // A paid setup whose time passed with no refund coming: the team takes it up with the customer, who hears so that day.
      if (row.paid && !refundAt && row.window_ends_at && new Date(row.window_ends_at) <= input.now)
        sent += await noticeOf(pool, row, `workspace-overdue:${row.order_id}`, overdueContent(), input)
    } catch (error) { console.error('[workspace-delay-notice] customer %s skipped: %s', row.customer_id, logText(error instanceof Error ? error : 'error')) }
  }
  return sent
}

/** The customer is told the workspace is late, and what follows once it is ready: the invitation to set a password, or for one who returns the sign-in there is. */
export function workspaceDelayContent({ returning, paid }: { returning: boolean; paid: boolean }): MailContent {
  return { title: { ar: 'مساحة عملك تحتاج وقتًا أطول', en: 'Your workspace is taking longer' }, tag: { ar: 'مساحة العمل', en: 'Workspace' },
    blocks: [
      ...(paid ? [{ type: 'p' as const, ar: 'دفعتك محفوظة، وسنتواصل معك إن احتاج التجهيز وقتًا أطول.', en: 'Your payment is safe, and we will contact you if the setup needs longer.' }] : []),
      { type: 'p', ar: `تجهيز مساحة عملك يستغرق أكثر من المتوقع. فريقنا يعمل عليها الآن ونتوقع حل المشكلة ${WORKSPACE_RESOLUTION_WINDOW.ar}. لا تحتاج إلى أي إجراء الآن.`,
        en: `Setting up your workspace is taking longer than expected. Our team is working on it and we expect to resolve it ${WORKSPACE_RESOLUTION_WINDOW.en}. You do not need to do anything now.` },
      returning ? { type: 'p', ar: 'بياناتك محفوظة كما هي، وتدخل بحسابك المعتاد.', en: 'Your data is kept as it is, and you sign in with your usual account.' }
        : { type: 'p', ar: 'عندما تجهز المساحة سيصلك بريد دعوة لتعيين كلمة مرورك والدخول.',
        en: 'Once the workspace is ready you will receive an invitation email to set your password and sign in.' },
    ] }
}

/** A day after the payment, the paid setup still not finished: the day its money goes back by itself. */
export function refundDayContent(on: string): MailContent {
  return { title: { ar: 'ما زلنا نجهّز مساحة عملك', en: 'We are still setting up your workspace' }, tag: { ar: 'مساحة العمل', en: 'Workspace' },
    blocks: [
      { type: 'p', ar: 'فريقنا يعمل على تجهيز مساحة عملك، ودفعتك محفوظة. لا تحتاج إلى أي إجراء الآن.', en: 'Our team is working on your workspace, and your payment is safe. You do not need to do anything now.' },
      { type: 'p', ar: `إن لم يكتمل التجهيز قبل ${on} نعيد إليك المبلغ كاملًا في ذلك اليوم، دون أن تطلب ذلك.`, en: `If the setup is not finished before ${on}, we return the full amount to you that day, without you asking.` },
    ] }
}

/** The window of a paid setup closed with no refund coming: the team contacts the customer about the payment. */
export function overdueContent(): MailContent {
  return { title: { ar: 'لم يكتمل تجهيز مساحة عملك بعد', en: 'Your workspace is not set up yet' }, tag: { ar: 'مساحة العمل', en: 'Workspace' },
    blocks: [
      { type: 'p', ar: 'لم نتمكن من إكمال تجهيز مساحة عملك في الوقت المتوقع. فريقنا يعمل عليه وسيتواصل معك بشأن دفعتك.', en: 'We could not finish setting up your workspace in the expected time. Our team is working on it and will contact you about your payment.' },
    ] }
}

async function noticeOf(pool: Pool, row: { order_id: string; customer_id: string; admin_login: string }, dedupe: string, content: MailContent, input: { mail: MailAdapter; signal?: AbortSignal }): Promise<number> {
  const inserted = await enqueueOutbox(pool, { kind: 'workspace.delay_notice', aggregate_id: row.customer_id, dedupe_key: dedupe, payload: { customer_id: row.customer_id } })
  const existing = (await pool.query("SELECT id,status FROM commercial_outbox WHERE kind='workspace.delay_notice' AND aggregate_id=$1 AND dedupe_key=$2", [row.customer_id, dedupe])).rows[0]
  if (!inserted && (!existing || !['failed', 'pending'].includes(existing.status))) return 0
  if (!inserted && existing.status === 'failed') await pool.query("UPDATE commercial_outbox SET status='pending',processed_at=NULL,payload=payload-'error',next_attempt_at=now() WHERE id=$1 AND status='failed'", [existing.id])
  const leaseUntil = await leaseOutboxRow(pool, existing.id)
  if (!leaseUntil) return 0
  if (input.signal?.aborted) { await releaseOutbox(pool, existing.id, leaseUntil); return 0 }
  try {
    await sendMail(input.mail, { to: row.admin_login, message_id: `${dedupe}@liwan`, content })
    await completeOutbox(pool, existing.id)
  } catch (error) {
    await failOutbox(pool, existing.id, error instanceof Error ? error.message.slice(0, 200) : 'workspace_delay_notice_failed')
    return 0
  }
  return 1
}
