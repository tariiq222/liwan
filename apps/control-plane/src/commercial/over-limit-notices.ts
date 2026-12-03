import type { Pool } from 'pg'
import type { MailAdapter } from './mail-adapter.js'
import { sendMail, type MailBlock, type MailContent } from './mail-layout.js'
import { completeOutbox, deferOutbox, failOutbox, leaseOutboxRow } from './outbox.js'
import type { FreeBaseLockCause } from '@liwan/commercial-contracts'
import { workspaceCard, workspaceOrigin, type ReturnOrigin } from './return-origin.js'

type LockNotice = { cause: FreeBaseLockCause; outcome?: 'converted' | 'kept_subset' | 'free_base' }

/** The mail for the cause that dropped the subscription to the free base, with the workspace card when its origin is known. */
export function overLimitNotice(payload: LockNotice, origin: string | null = null, name: string | null = null): MailContent {
  const { title, blocks } = overLimitBody(payload)
  return { title, tag: { ar: 'الاشتراك', en: 'Subscription' },
    blocks: [...blocks, ...(origin ? [{ type: 'button', ar: 'صفحة الاشتراك', en: 'Subscription', url: `${origin}/subscription` } as const] : []), ...workspaceCard(name, origin)] }
}

function overLimitBody(payload: LockNotice): { title: { ar: string; en: string }; blocks: MailBlock[] } {
  const p = (ar: string, en: string): MailBlock => ({ type: 'p', ar, en })
  const buyAgain = p('يمكنك شراء المزايا مجددًا من صفحة الاشتراك.', 'You can buy the features again from Subscription.')
  if (payload.cause === 'refund') return { title: { ar: 'تحديث اشتراكك بعد الاسترداد', en: 'Your subscription after the refund' }, blocks: [
    p('سجّلنا استرداد دفعتك الأولى، فعاد اشتراكك إلى القاعدة المجانية.', 'Your first payment was refunded, so your subscription is back on the free base.'), buyAgain] }
  if (payload.cause === 'cancelled') return { title: { ar: 'انتهى اشتراكك المدفوع', en: 'Your paid subscription ended' }, blocks: [
    p('انتهت مدة اشتراكك بعد إلغاء التجديد، وعادت مساحة عملك إلى القاعدة المجانية.', 'Your subscription ended after you cancelled the renewal, and your workspace is back on the free base.'),
    p('بياناتك محفوظة، والتطبيقات غير المشمولة فيها للقراءة والتصدير فقط.', 'Your data is kept, and apps the free base does not include are read-only and exportable.'),
    p('يمكنك الاشتراك من جديد في أي وقت من صفحة الاشتراك.', 'You can subscribe again any time from Subscription.')] }
  const title = { ar: 'تحديث اشتراكك بعد انتهاء التجربة', en: 'Your subscription after the trial' }
  if (payload.cause === 'first_invoice_unpaid') return { title, blocks: [
    p('انتهت مهلة دفع الفاتورة الأولى.', 'The grace period for the first invoice ended.'), buyAgain] }
  if (payload.outcome === 'kept_subset') return { title, blocks: [
    p('انتهت تجربتك وبقيت التطبيقات التي دفعت ثمنها.', 'Your trial ended and the apps you paid for remain.'),
    p('بياناتك محفوظة، والتطبيقات الأخرى للقراءة والتصدير فقط، ويُقيَّد الاستخدام الزائد على حدود باقتك.', 'Your data is kept, the other apps are read-only and exportable, and usage above your plan limits is restricted.'),
    p('يمكنك إضافة أي تطبيق في أي وقت من صفحة الاشتراك.', 'You can add any app at any time from Subscription.')] }
  return { title, blocks: [
    p('انتهت تجربتك ولم يصلنا دفع، فعادت مساحة عملك إلى القاعدة المجانية.', 'Your trial ended and no payment arrived, so your workspace is back on the free base.'),
    p('بياناتك محفوظة، والتطبيقات غير المشمولة فيها للقراءة والتصدير فقط.', 'Your data is kept, and apps the free base does not include are read-only and exportable.'),
    p('يمكنك الاشتراك في أي وقت من صفحة الاشتراك.', 'You can subscribe at any time from Subscription.')] }
}

/**
 * Sends the notice queued when the lock applies. One email per subscription (the outbox key), leased so two workers
 * send it once; a send that fails is deferred and retried, and a customer with no address fails the row loudly.
 */
export async function sendOverLimitNotices(pool: Pool, input: { mail: MailAdapter; returnOrigin?: ReturnOrigin; signal?: AbortSignal }): Promise<number> {
  const rows = (await pool.query(`SELECT o.id,o.payload,c.id AS customer_id,c.name,c.admin_login FROM commercial_outbox o JOIN subscriptions s ON s.id::text=o.aggregate_id
    JOIN customers c ON c.id=s.customer_id WHERE o.kind='free_base.locked' AND o.status='pending' AND o.next_attempt_at <= now() ORDER BY o.created_at,o.id LIMIT 20`)).rows
  let sent = 0
  for (const row of rows) {
    if (input.signal?.aborted) return sent
    if (!await leaseOutboxRow(pool, row.id)) continue
    if (!row.admin_login) { await failOutbox(pool, row.id, 'no_recipient'); continue }
    try {
      const notice = overLimitNotice(row.payload, await workspaceOrigin(input.returnOrigin, row.customer_id), row.name)
      await sendMail(input.mail, { to: row.admin_login, message_id: `over-limit-${row.id}@liwan`, content: notice })
      await completeOutbox(pool, row.id)
      sent++
    } catch (error) { await deferOutbox(pool, row.id, error instanceof Error ? error.message.slice(0, 200) : 'over_limit_notice_failed') }
  }
  return sent
}
