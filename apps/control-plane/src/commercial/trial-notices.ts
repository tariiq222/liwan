import type { Pool } from 'pg'
import { daysBetween, riyadhDate } from '@liwan/commercial-contracts'
import { firstPeriodOwesSql } from './agreement-records.js'
import { returnUnderWaySql } from './customer-return.js'
import { invoiceHeldSql } from './invoice-due.js'
import type { MailAdapter } from './mail-adapter.js'
import { sendMail, type MailBlock, type MailContent } from './mail-layout.js'
import { completeOutbox, enqueueOutbox, failOutbox, leaseOutboxRow, releaseOutbox } from './outbox.js'
import { TRIAL_NOTICE_DAYS } from './notice-timings.js'
import { daysText, formatMoney } from './billing-notices.js'
import { workspaceCard, workspaceOrigin, type ReturnOrigin } from './return-origin.js'
import { logText } from '../log-text.js'

/**
 * One email per notice threshold and subscription. The in-app banner is always available from
 * `trial_ends_at`; email is an additional channel and its absence never changes the state.
 * After `signal` (worker shutdown) no further notice is queued or sent; the next run catches up.
 * One subscription that fails is logged and skipped, never allowed to stop everyone else's notices, and a row is sent by
 * the one worker that leases it.
 */
export async function sendTrialNotices(pool: Pool, input: { now: Date; mail: MailAdapter; returnOrigin?: ReturnOrigin; signal?: AbortSignal }): Promise<number> {
  if (input.signal?.aborted) return 0
  const rows = (await pool.query(`SELECT s.id,s.customer_id,s.trial_ends_at,sr.snapshot->'trial_days' AS trial_days,${firstPeriodOwesSql('sr')} AS owes,c.admin_login,c.name AS customer_name,
      i.number,i.total_minor,i.currency,i.exponent
    FROM subscriptions s JOIN subscription_revisions sr ON sr.id=s.applied_revision_id
    JOIN customers c ON c.id=s.customer_id
    LEFT JOIN LATERAL (SELECT fi.* FROM invoices fi JOIN renewals r ON r.invoice_id=fi.id
      WHERE fi.subscription_id=s.id AND fi.status='issued' AND r.status<>'superseded' ORDER BY r.period_start LIMIT 1) i ON true
    WHERE s.state='trialing' AND NOT s.manual_suspension AND s.trial_ends_at IS NOT NULL AND NOT ${returnUnderWaySql('s')} AND NOT COALESCE(${invoiceHeldSql('i.id')},false) ORDER BY s.id`)).rows
  let sent = 0
  for (const row of rows) {
    if (input.signal?.aborted) return sent
    try { sent += await noticesOf(pool, row, input) }
    catch (error) { console.error('[trial-notices] subscription %s skipped: %s', row.id, logText(error instanceof Error ? error : 'error')) }
  }
  return sent
}

type TrialEnding = { trialEnds: string; daysLeft: number; owes: boolean; origin: string | null; name: string | null
  /** The first invoice, once it is issued. */
  invoice: { number: string | null; total: Parameters<typeof formatMoney>[0] } | null }

/** The trial-ending mail: the date, the first invoice and what happens when it stays unpaid. */
export function trialEndingContent(t: TrialEnding): MailContent {
  const p = (ar: string, en: string): MailBlock => ({ type: 'p', ar, en })
  const number = t.invoice?.number ? ` ${t.invoice.number}` : ''
  return { title: { ar: 'تجربتك على وشك الانتهاء', en: 'Your trial is ending soon' }, tag: { ar: 'التجربة', en: 'Trial' },
    blocks: [
      t.daysLeft === 0
        ? p(`تنتهي تجربتك اليوم ${t.trialEnds}.`, `Your trial ends today, ${t.trialEnds}.`)
        : p(`تنتهي تجربتك في ${t.trialEnds} (باقي ${daysText(t.daysLeft, 'ar')}).`, `Your trial ends on ${t.trialEnds} (${daysText(t.daysLeft, 'en')} left).`),
      ...(t.owes ? [
        ...(t.invoice ? [p(`فاتورتك الأولى${number} بمبلغ ${formatMoney(t.invoice.total, 'ar')} شاملًا الضريبة، وتستحق في ${t.trialEnds}.`,
          `Your first invoice${number} is ${formatMoney(t.invoice.total, 'en')} including tax, due on ${t.trialEnds}.`)] : []),
        p('إن بقيت دون سداد بعد ذلك صارت مساحة العمل للقراءة والتصدير فقط، وتبقى بياناتك محفوظة.', 'If it stays unpaid after that, your workspace becomes read-only: view and export only. Your data is kept.'),
      ] : [p('يستمر اشتراكك بعد التجربة دون رسوم.', 'Your subscription continues after the trial at no charge.')]),
      ...(t.origin ? [t.invoice
        ? { type: 'button', ar: 'ادفع الفاتورة', en: 'Pay the invoice', url: `${t.origin}/subscription` } as const
        : { type: 'button', ar: 'صفحة الاشتراك', en: 'Subscription', url: `${t.origin}/subscription` } as const] : []),
      ...workspaceCard(t.name, t.origin),
    ] }
}

async function noticesOf(pool: Pool, row: Record<string, any>, input: { now: Date; mail: MailAdapter; returnOrigin?: ReturnOrigin; signal?: AbortSignal }): Promise<number> {
  const daysLeft = daysBetween(riyadhDate(input.now), riyadhDate(new Date(row.trial_ends_at)))
  const trialEnds = riyadhDate(new Date(row.trial_ends_at))
  if (daysLeft < 0) return 0
  // The tightest threshold of TRIAL_NOTICE_DAYS already reached, so a scheduler that missed days sends one notice. The end day and the
  // threshold are the dedupe key: a late run sends each notice once, and an extended trial is reminded of its new end.
  const threshold = TRIAL_NOTICE_DAYS.filter(days => days < row.trial_days && daysLeft <= days).sort((a, b) => a - b)[0]
  if (threshold === undefined || input.signal?.aborted) return 0
  const dedupe = `trial-notice:${row.id}:${trialEnds}:${threshold}`
  const inserted = await enqueueOutbox(pool, { kind: 'trial.notice', aggregate_id: row.id, dedupe_key: dedupe,
    payload: { subscription_id: row.id, days_left: daysLeft, trial_ends_at: trialEnds } })
  if (input.signal?.aborted) return 0
  const existing = (await pool.query("SELECT id,status FROM commercial_outbox WHERE kind='trial.notice' AND aggregate_id=$1 AND dedupe_key=$2", [row.id, dedupe])).rows[0]
  if (input.signal?.aborted) return 0
  // A failed send, or one interrupted after the row was queued but before delivery, is retried on the next run;
  // only a completed row is left alone.
  if (!inserted && (!existing || !['failed', 'pending'].includes(existing.status))) return 0
  if (!inserted && existing.status === 'failed') await pool.query("UPDATE commercial_outbox SET status='pending',processed_at=NULL,payload=payload-'error',next_attempt_at=now() WHERE id=$1 AND status='failed'", [existing.id])
  if (input.signal?.aborted) return 0
  const leaseUntil = await leaseOutboxRow(pool, existing.id)
  if (!leaseUntil) return 0
  if (input.signal?.aborted) {
    await releaseOutbox(pool, existing.id, leaseUntil)
    return 0
  }
  if (!row.admin_login) { await completeOutbox(pool, existing.id); return 1 }
  let deliveryStarted = false
  try {
    const origin = await workspaceOrigin(input.returnOrigin, row.customer_id)
    if (input.signal?.aborted) {
      await releaseOutbox(pool, existing.id, leaseUntil)
      return 0
    }
    const content = trialEndingContent({ trialEnds, daysLeft, owes: row.owes, origin, name: row.customer_name,
      invoice: row.total_minor === null ? null : { number: row.number, total: { minor: Number(row.total_minor), currency: row.currency, exponent: row.exponent } } })
    deliveryStarted = true
    await sendMail(input.mail, { to: row.admin_login, message_id: `trial-${row.id}-${dedupe}@liwan`, content })
    await completeOutbox(pool, existing.id)
  } catch (error) {
    if (!deliveryStarted && input.signal?.aborted) {
      await releaseOutbox(pool, existing.id, leaseUntil)
      return 0
    }
    await failOutbox(pool, existing.id, error instanceof Error ? error.message.slice(0, 200) : 'trial_notice_failed')
  }
  return 1
}
