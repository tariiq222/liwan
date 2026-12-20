import type { Pool } from 'pg'
import { daysBetween, riyadhDate } from '@liwan/commercial-contracts'
import type { MailAdapter } from './mail-adapter.js'
import { sendMail, type MailBlock, type MailContent } from './mail-layout.js'
import { completeOutbox, deferOutbox, enqueueOutbox, failOutbox, leaseOutboxRow } from './outbox.js'
import { daysText } from './billing-notices.js'
import { CANCELLATION_NOTICE_KIND, type CancellationNoticePayload } from './subscription-end.js'
import { CANCELLATION_REMINDER_DAYS } from './notice-timings.js'
import { FIRST_INVOICE_VOID_DAYS } from './first-period.js'
import { workspaceCard, workspaceOrigin, type ReturnOrigin } from './return-origin.js'

/** One cancellation notice as mail content. */
export function cancellationNotice(payload: CancellationNoticePayload, daysLeft: number, origin: string | null = null, name: string | null = null): MailContent {
  const on = payload.effective_on
  const last = new Date(Date.parse(`${on}T00:00:00Z`) - 86_400_000).toISOString().slice(0, 10)
  const p = (ar: string, en: string): MailBlock => ({ type: 'p', ar, en })
  const bodies: Record<CancellationNoticePayload['type'], { title: { ar: string; en: string }; blocks: MailBlock[] }> = {
    cancelled: { title: { ar: 'ألغينا تجديد اشتراكك', en: 'Your renewal is cancelled' }, blocks: [
      p(`تبقى تطبيقاتك المدفوعة متاحة حتى ${last}. في ${on} ينتهي الاشتراك وتصبح مساحة العمل للقراءة والتصدير فقط.`, `Your paid apps stay available through ${last}. On ${on} the subscription ends and your workspace becomes read-only, with export.`),
      p('بياناتك محفوظة ويمكنك تصديرها.', 'Your data is kept and you can export it.'),
      p(`إن غيّرت رأيك فاستأنف الاشتراك من صفحة الاشتراك قبل ${on}.`, `If you change your mind, resume the subscription from Subscription before ${on}.`)] },
    resumed: { title: { ar: 'استأنفنا اشتراكك', en: 'Your subscription is resumed' }, blocks: [
      p(`أُلغي طلب الإلغاء، وسيتجدد اشتراكك في ${on} كالمعتاد.`, `The cancellation was withdrawn. Your subscription renews on ${on} as usual.`)] },
    ending_soon: { title: { ar: 'فترة اشتراكك المدفوع تنتهي قريبًا', en: 'Your paid period ends soon' }, blocks: [
      p(`لأنك ألغيت التجديد، تبقى تطبيقاتك المدفوعة متاحة حتى ${last}. في ${on} (بعد ${daysText(daysLeft, 'ar')}) تصبح مساحة العمل للقراءة والتصدير فقط وتبقى بياناتك محفوظة.`,
        `Because you cancelled the renewal, your paid apps stay available through ${last}. On ${on} (in ${daysText(daysLeft, 'en')}) your workspace becomes read-only, with export, and your data is kept.`),
      p('لإبقاء اشتراكك استأنفه من صفحة الاشتراك.', 'To keep your subscription, resume it from Subscription.')] },
    ended: { title: { ar: 'انتهى اشتراكك', en: 'Your subscription ended' }, blocks: [
      payload.type === 'ended' && payload.cause === 'refund'
        ? p(`سجّلنا استرداد دفعتك الأولى، فانتهى اشتراكك في ${on}.`, `Your first payment was refunded, so your subscription ended on ${on}.`)
        : payload.type === 'ended' && payload.cause === 'first_invoice_unpaid'
        ? p(`بقيت فاتورتك الأولى بعد التجربة دون سداد ${daysText(FIRST_INVOICE_VOID_DAYS, 'ar')} بعد استحقاقها، فألغيناها وانتهى اشتراكك في ${on}.`,
            `Your first invoice after the trial stayed unpaid for ${daysText(FIRST_INVOICE_VOID_DAYS, 'en')} after it was due, so we cancelled it and your subscription ended on ${on}.`)
        : payload.type === 'ended' && payload.cause === 'return_undelivered'
        ? p(`لم نتمكن من تجهيز تجربتك الجديدة في وقتها، فأوقفناها في ${on}. سيتواصل معك فريق المبيعات.`, `We could not get your new trial ready in time, so we stopped it on ${on}. The sales team will contact you.`)
        : p(`انتهى اشتراكك في ${on}.`, `Your subscription ended on ${on}.`),
      p('بياناتك محفوظة، ومساحة عملك الآن للقراءة والتصدير فقط، ولا فواتير مستحقة عليك.', 'Your data is kept, your workspace is now read-only, with export, and you owe nothing.')] },
  }
  const body = bodies[payload.type]
  return { title: body.title, tag: { ar: 'الاشتراك', en: 'Subscription' },
    blocks: [...body.blocks, ...(origin ? [{ type: 'button', ar: 'صفحة الاشتراك', en: 'Subscription', url: `${origin}/subscription` } as const] : []), ...workspaceCard(name, origin)] }
}

/** The renewal date the cancellation takes effect on, if the renewal is still cancelled for it and has not ended. */
async function stillCancelledFor(pool: Pool, payload: CancellationNoticePayload): Promise<{ customer_id: string; name: string; admin_login: string | null } | undefined> {
  return (await pool.query(`SELECT c.id AS customer_id,c.name,c.admin_login FROM subscriptions s JOIN customers c ON c.id=s.customer_id WHERE s.id=$1
    AND s.cancel_requested_at IS NOT NULL AND s.renewal_at::text=$2`, [payload.subscription_id, payload.effective_on])).rows[0]
}

async function endedRecipient(pool: Pool, subscriptionId: string): Promise<{ customer_id: string; name: string; admin_login: string | null } | undefined> {
  return (await pool.query("SELECT c.id AS customer_id,c.name,c.admin_login FROM subscriptions s JOIN customers c ON c.id=s.customer_id WHERE s.id=$1 AND s.state='cancelled'", [subscriptionId])).rows[0]
}

async function queueReminders(pool: Pool, today: string): Promise<void> {
  const ending = (await pool.query(`SELECT s.id,s.renewal_at::text AS renewal_on FROM subscriptions s
    WHERE s.cancel_requested_at IS NOT NULL AND NOT s.manual_suspension AND s.renewal_at <= $1::date + $2::int`,
  [today, CANCELLATION_REMINDER_DAYS])).rows
  for (const row of ending) {
    if (daysBetween(today, row.renewal_on) < 1) continue
    await enqueueOutbox(pool, { kind: CANCELLATION_NOTICE_KIND, aggregate_id: row.id, dedupe_key: `ending_soon:${row.id}:${row.renewal_on}`,
      payload: { type: 'ending_soon', subscription_id: row.id, effective_on: row.renewal_on } satisfies CancellationNoticePayload })
  }
}

/**
 * Queues the reminder for cancellations that end within three days, then sends every pending cancellation notice. Each row is
 * leased so two workers send it once and is checked against the live subscription just before sending: a "cancelled" or
 * "ending soon" notice for a cancellation that was withdrawn (or whose date moved) is closed, and so is a "resumed" notice for
 * a subscription cancelled again.
 */
export async function sendCancellationNotices(pool: Pool, input: { now: Date; mail: MailAdapter; returnOrigin?: ReturnOrigin; signal?: AbortSignal }): Promise<number> {
  if (input.signal?.aborted) return 0
  const today = riyadhDate(input.now)
  await queueReminders(pool, today)
  const rows = (await pool.query(`SELECT id,payload FROM commercial_outbox WHERE kind=$1 AND status='pending' AND next_attempt_at <= now()
    ORDER BY created_at,id LIMIT 50`, [CANCELLATION_NOTICE_KIND])).rows as { id: string; payload: CancellationNoticePayload }[]
  let sent = 0
  for (const row of rows) {
    if (input.signal?.aborted) return sent
    if (!await leaseOutboxRow(pool, row.id)) continue
    try {
      const { payload } = row
      const recipient = payload.type === 'resumed'
        ? (await pool.query(`SELECT c.id AS customer_id,c.name,c.admin_login FROM subscriptions s JOIN customers c ON c.id=s.customer_id WHERE s.id=$1 AND s.cancel_requested_at IS NULL`, [payload.subscription_id])).rows[0]
        : payload.type === 'ended' ? await endedRecipient(pool, payload.subscription_id) : await stillCancelledFor(pool, payload)
      if (!recipient) { await completeOutbox(pool, row.id); continue }
      if (!recipient.admin_login) { await failOutbox(pool, row.id, 'no_recipient'); continue }
      const notice = cancellationNotice(payload, daysBetween(today, payload.effective_on), await workspaceOrigin(input.returnOrigin, recipient.customer_id), recipient.name)
      await sendMail(input.mail, { to: recipient.admin_login, message_id: `cancellation-${row.id}@liwan`, content: notice })
      await completeOutbox(pool, row.id)
      sent++
    } catch (error) { await deferOutbox(pool, row.id, error instanceof Error ? error.message.slice(0, 200) : 'cancellation_notice_failed') }
  }
  return sent
}
