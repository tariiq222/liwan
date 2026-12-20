import type { Pool } from 'pg'
import { daysBetween, riyadhDate } from '@liwan/commercial-contracts'
import { trialHeldSql } from './invoice-due.js'
import type { MailAdapter } from './mail-adapter.js'
import { sendMail, type MailBlock, type MailContent } from './mail-layout.js'
import { completeOutbox, enqueueOutbox, failOutbox, leaseOutboxRow, releaseOutbox } from './outbox.js'
import { trialEndPreview } from './trial-preview.js'
import { pinnedPolicyIssue } from './policies.js'
import { paidTrialLines } from './trial-ledger.js'
import { TRIAL_NOTICE_DAYS } from './notice-timings.js'
import { cadenceText, countText, daysText, formatMoney, storageText } from './billing-notices.js'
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
  const rows = (await pool.query(`SELECT s.*,p.trial_days,sr.snapshot,c.admin_login,c.name AS customer_name
    FROM subscriptions s JOIN subscription_revisions sr ON sr.id=s.applied_revision_id
    JOIN plan_revisions p ON p.id=(sr.snapshot->>'plan_revision_id')::uuid
    JOIN customers c ON c.id=s.customer_id
    WHERE s.state='trialing' AND NOT s.manual_suspension AND s.trial_ends_at IS NOT NULL AND NOT ${trialHeldSql('s.id')} ORDER BY s.id`)).rows
  let sent = 0
  for (const row of rows) {
    if (input.signal?.aborted) return sent
    try { sent += await noticesOf(pool, row, input) }
    catch (error) { console.error('[trial-notices] subscription %s skipped: %s', row.id, logText(error instanceof Error ? error : 'error')) }
  }
  return sent
}

type TrialEnding = { trialEnds: string; daysLeft: number; limits: { users: number; storage_mb: number; extra_branches: number }; price: Parameters<typeof formatMoney>[0] | null
  cadence: Parameters<typeof cadenceText>[0]; priceShown: boolean; partlyPaid: boolean; origin: string | null; name: string | null }

/** The trial-ending mail: the date, what stays, the limits after the trial and the price to keep the apps (no price line when `priceShown` is false). */
export function trialEndingContent(t: TrialEnding): MailContent {
  const p = (ar: string, en: string): MailBlock => ({ type: 'p', ar, en })
  return { title: { ar: 'تجربتك على وشك الانتهاء', en: 'Your trial is ending soon' }, tag: { ar: 'التجربة', en: 'Trial' },
    blocks: [
      p(`تنتهي تجربتك في ${t.trialEnds} (باقي ${daysText(t.daysLeft, 'ar')}).`, `Your trial ends on ${t.trialEnds} (${daysText(t.daysLeft, 'en')} left).`),
      p('تبقى المزايا المضمنة والمشتراة. تصبح التطبيقات الأخرى للقراءة والتصدير فقط.', 'Included and purchased features stay. Other trial apps become read and export only.'),
      p(`الحدود بعد التجربة: ${countText(t.limits.users, 'user', 'ar')}، ${storageText(t.limits.storage_mb, 'ar')} للتخزين، ${countText(t.limits.extra_branches, 'branch', 'ar')}.`,
        `Limits after the trial: ${countText(t.limits.users, 'user', 'en')}, ${storageText(t.limits.storage_mb, 'en')} storage, ${countText(t.limits.extra_branches, 'branch', 'en')}.`),
      ...(t.priceShown ? [
        t.price
          ? p(`لتستمر تطبيقاتك بعد التجربة: ${formatMoney(t.price, 'ar')} ${cadenceText(t.cadence, 'ar')}. اشترك من صفحة الاشتراك بزر «راجع الاشتراك».${t.partlyPaid ? ' ستكون الفاتورة الأولى أقل لأن جزءًا من الفترة مدفوع.' : ''}`,
              `To keep your apps after the trial: ${formatMoney(t.price, 'en')} ${cadenceText(t.cadence, 'en')}. Subscribe from Subscription with "Review subscription".${t.partlyPaid ? ' Your first invoice will be lower because part of the period is already paid.' : ''}`)
          : p('تستمر خطتك مجانًا بعد التجربة.', 'Your plan continues free after the trial.')
      ] : []),
      ...(t.origin ? [{ type: 'button', ar: 'راجع الاشتراك', en: 'Review subscription', url: `${t.origin}/subscription` } as const] : []),
      ...workspaceCard(t.name, t.origin),
      { type: 'note', ar: 'راجع صفحة الاشتراك لمعرفة الاستخدام الزائد، وصدّر الملفات التي تحتاجها قبل انتهاء التجربة.', en: 'Check Subscription for excess usage and export the files you need before the trial ends.' },
    ] }
}

async function noticesOf(pool: Pool, row: Record<string, any>, input: { now: Date; mail: MailAdapter; returnOrigin?: ReturnOrigin; signal?: AbortSignal }): Promise<number> {
  const daysLeft = daysBetween(riyadhDate(input.now), riyadhDate(new Date(row.trial_ends_at)))
  const trialEnds = riyadhDate(new Date(row.trial_ends_at))
  let sent = 0
  // The thresholds of TRIAL_NOTICE_DAYS (days before the end): <= so a missed scheduler day catches up; the threshold,
  // not the current day, is the dedupe key, so a late run still sends each notice once.
  for (const threshold of TRIAL_NOTICE_DAYS.filter(days => days < Number(row.trial_days))) {
    if (daysLeft > threshold) continue
    if (input.signal?.aborted) return sent
    const dedupe = `trial-notice:${row.id}:${threshold}`
    const inserted = await enqueueOutbox(pool, { kind: 'trial.notice', aggregate_id: row.id, dedupe_key: dedupe,
      payload: { subscription_id: row.id, days_left: daysLeft, trial_ends_at: trialEnds } })
    if (input.signal?.aborted) return sent
    const existing = (await pool.query("SELECT id,status FROM commercial_outbox WHERE kind='trial.notice' AND aggregate_id=$1 AND dedupe_key=$2", [row.id, dedupe])).rows[0]
    if (input.signal?.aborted) return sent
    // A failed send, or one interrupted after the row was queued but before delivery, is retried on the next run;
    // only a completed row is left alone.
    if (!inserted && (!existing || !['failed', 'pending'].includes(existing.status))) continue
    if (!inserted && existing.status === 'failed') await pool.query("UPDATE commercial_outbox SET status='pending',processed_at=NULL,payload=payload-'error',next_attempt_at=now() WHERE id=$1 AND status='failed'", [existing.id])
    if (input.signal?.aborted) return sent
    const leaseUntil = await leaseOutboxRow(pool, existing.id)
    if (!leaseUntil) continue
    if (input.signal?.aborted) {
      await releaseOutbox(pool, existing.id, leaseUntil)
      return sent
    }
    sent++
    if (!row.admin_login) { await completeOutbox(pool, existing.id); continue }
    let deliveryStarted = false
    try {
      const preview = await trialEndPreview(pool, row.customer_id, input.now)
      if (input.signal?.aborted) {
        await releaseOutbox(pool, existing.id, leaseUntil)
        return sent - 1
      }
      const { limits, price_after_trial: price } = preview
      const priceShown = !(await pinnedPolicyIssue(pool, row.snapshot.policy_revision_id))
      const cadence = row.snapshot.cadence
      // The first charge at checkout skips what the trial already paid; the price below is the recurring one.
      const partlyPaid = price !== null && (await paidTrialLines(pool, row.id, input.now)).length > 0
      const origin = await workspaceOrigin(input.returnOrigin, row.customer_id)
      const content = trialEndingContent({ trialEnds, daysLeft, limits, price, priceShown, cadence, partlyPaid, origin, name: row.customer_name })
      deliveryStarted = true
      await sendMail(input.mail, { to: row.admin_login, message_id: `trial-${row.id}-${dedupe}@liwan`, content })
      await completeOutbox(pool, existing.id)
    } catch (error) {
      if (!deliveryStarted && input.signal?.aborted) {
        await releaseOutbox(pool, existing.id, leaseUntil)
        return sent - 1
      }
      await failOutbox(pool, existing.id, error instanceof Error ? error.message.slice(0, 200) : 'trial_notice_failed')
    }
  }
  return sent
}
