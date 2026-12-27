import type { Pool } from 'pg'
import { billingFedSql } from '../entitlements/billing-fed.js'
import type { MailAdapter } from './mail-adapter.js'
import { englishWorkspaceName, sendMail, type MailBlock, type MailContent } from './mail-layout.js'
import { completeOutbox, deferOutbox, enqueueOutbox, failOutbox, leaseOutboxRow } from './outbox.js'
import { countText, daysText } from './billing-notices.js'
import { TENANT_DELETION_REMINDER_DAYS } from './notice-timings.js'
import { isTenantHost, workspaceCard, workspaceOrigin, type ReturnOrigin } from './return-origin.js'
import { BUSINESS_TIME_ZONE, TENANT_DELETION_HOLD_HOURS, TENANT_DELETION_LAST_CALL_HOURS } from '@liwan/commercial-contracts'
import { DELETION_CODE_TTL_MINUTES, TENANT_DELETION_NOTICE_KIND, type DeletionNoticePayload } from './tenant-deletion.js'

type Language = 'ar' | 'en'
export type DeletionNoticeContext = { name: string; origin?: string | null; tenantHost?: boolean; due_on: string | null; final_at: string | null; cards_unremoved?: number; relay_skipped?: boolean; team_managed?: boolean; renewal_outcome: string | null; renewal_refusal: string | null }

/** Why the paid renewal could not be stopped, in words, for the customer and the owner. */
const REFUSAL_WORDS: Record<string, Record<Language, string>> = {
  nothing_to_cancel: { ar: 'مساحتك على القاعدة المجانية', en: 'your workspace is on the free base' },
  no_subscription: { ar: 'لا يوجد اشتراك', en: 'there is no subscription' },
  cancel_trial_unsupported: { ar: 'الاشتراك تجربة وتنتهي وحدها', en: 'the subscription is a trial and ends by itself' },
  subscription_past_due: { ar: 'عليك فاتورة متأخرة', en: 'an invoice is overdue' },
  lock_pending: { ar: 'يجري تطبيق انتقال إلى القاعدة المجانية', en: 'a move to the free base is being applied' },
  subscription_suspended: { ar: 'الاشتراك موقوف', en: 'the subscription is suspended' },
  subscription_change_pending: { ar: 'هناك تغيير في الاشتراك قيد المعالجة', en: 'a subscription change is still being processed' },
  renewal_in_progress: { ar: 'يجري تطبيق تجديد مدفوع', en: 'a paid renewal is being applied' },
  subscription_required: { ar: 'الاشتراك بلا باقة مطبّقة', en: 'the subscription has no applied plan' },
}
const FREE_BASE_REFUSALS = ['nothing_to_cancel', 'no_subscription']

/** The reason a renewal was not stopped, in words; unknown codes are named rather than hidden. */
export const refusalWords = (refusal: string | null, language: Language) => REFUSAL_WORDS[refusal ?? '']?.[language] ?? refusal ?? ''
/** True when the renewal was not stopped and a paid subscription may still bill: the free base and a missing subscription owe nothing. */
export const renewalMayStillBill = (outcome: string | null, refusal: string | null) => outcome === 'not_cancellable' && !FREE_BASE_REFUSALS.includes(refusal ?? '')

type Bi = { ar: string; en: string }
const block = (line: Bi): MailBlock => ({ type: 'p', ...line })
const noteBlock = (line: Bi): MailBlock => ({ type: 'note', ...line })

const WHAT_IS_DELETED: Bi = {
  ar: 'عند بدء الحذف نحذف بيانات المساحة وملفاتها، ثم نسخها الاحتياطية، وقد يستغرق ذلك وقتًا أطول وتصلك رسالة الاكتمال بعده. لا يمكن استرجاعها. نحتفظ بالفواتير وسجلات الدفع للمحاسبة.',
  en: 'When the deletion starts we delete the workspace data and files, and then its backups, which can take longer; the completion mail follows. They cannot be recovered. We keep invoices and payment records for accounting.',
}
/** Said together wherever backups are claimed deleted: what happens to an update's temporary snapshot, and that the control plane's own database backups outlive the deletion. */
const WHAT_REMAINS: Bi[] = [
  { ar: 'عند تحديث النظام قد تُؤخذ نسخة كاملة مؤقتة من مساحة العمل وتبقى فترة بعد التحديث. إن حُذفت المساحة والنسخة قائمة، نحذف النسخة معها، ونرسل رسالة الاكتمال بعد أن نتحقق من زوالها.',
    en: 'When we update the system, a temporary full copy of the workspace may be made and kept for a while after the update. If the workspace is deleted while that copy exists, we delete the copy as well, and we send the completion mail after we have checked that the copy is gone.' },
  { ar: 'أما سجلات حسابك في نظامنا فقد تبقى في نسخه الاحتياطية الداخلية بعد إزالتها منه، إلى أن تنتهي صلاحية تلك النسخ وفق جدول الاحتفاظ لدينا، وقد تبقى كذلك في نسخة التحديث المؤقتة حتى التحديث التالي أو التنظيف. ونسخ سجلات الحساب هذه ليس فيها شيء من محتوى مساحة العمل.',
    en: 'Our system\'s internal backups may still hold your account records after we remove them from it, until those backups expire under our retention schedule; a temporary update copy may also hold them until the next update or clean-up. The copies of these account records hold none of your workspace content.' },
]
/** Until when the request can still be withdrawn: the end of the final hold (Riyadh time). */
const howToWithdraw = (until: string): Bi => ({
  ar: `يمكنك سحب الطلب حتى ${until} بتوقيت الرياض من صفحة الاشتراك (قسم حذف مساحة العمل) أو بمراسلتنا. مساحتك تعمل حتى ذلك الوقت.`,
  en: `You can withdraw the request until ${until} Riyadh time from Subscription (Delete workspace) or by writing to us. Your workspace keeps working until then.`,
})
/** What the deletion did to saved cards and to the TikTok relay, in words that follow what actually happened. */
const cardsSentence = (unremoved: number): Bi => unremoved === 0
  ? { ar: 'حُذفت بطاقات الدفع المحفوظة.', en: 'The saved payment cards were deleted.' }
  : { ar: 'تعذّر حذف بعض بطاقات الدفع المحفوظة عند مزود الدفع الآن. سنعيد المحاولة ويزيلها فريقنا، ولا يمكن خصم أي مبلغ منها.', en: 'Some saved payment cards could not be deleted at the payment provider yet. We keep retrying and our team will remove them; nothing can be charged to them.' }
const relaySentence = (skipped: boolean): Bi[] => !skipped ? [] : [{ ar: 'لم نفصل ربط حسابات TikTok من جهتنا، فافصل تفويض التطبيق من حساب TikTok.', en: 'We did not disconnect TikTok accounts on our side, so remove the app authorisation in your TikTok account.' }]
/** Confirming turns automatic card renewal off whatever else happens; withdrawing never turns it back on. */
const AUTO_RENEW: Bi = {
  ar: 'أوقفنا أيضًا التجديد التلقائي بالبطاقة المحفوظة. سحب الطلب لا يعيده، فعّله من صفحة الاشتراك إن أردته.',
  en: 'We also turned off automatic renewal by saved card. Withdrawing the request does not turn it back on; enable it from Subscription if you want it.',
}
const AUTO_RENEW_STAYS_OFF: Bi = {
  ar: 'التجديد التلقائي بالبطاقة ما زال متوقفًا، فعّله من صفحة الاشتراك إن أردته.',
  en: 'Automatic renewal by saved card is still off; enable it from Subscription if you want it.',
}
const RESTORE_REASON: Bi = {
  ar: 'جدّدنا هذه المهلة لأننا استعدنا نظامنا من نسخة احتياطية قد لا تحمل سحبًا أجريته مؤخرًا. إن كنت قد سحبت الطلب فتحقق منه الآن وأعد سحبه.',
  en: 'We renewed this hold because our system was restored from a backup that may not carry a withdrawal you made recently. If you already withdrew the request, check it now and withdraw it again.',
}
/** What the deletion does to what only the customer holds: nothing in LiwanOS can reach these accounts. */
const CUSTOMER_OWNED: Bi = {
  ar: 'عليك حذف ما لا نستطيع حذفه نيابةً عنك: الـwebhook والرمز المميز في حسابك لدى Meta (واتساب)، والـwebhook في حساب بوابة الدفع، وتفويض تطبيق TikTok.',
  en: 'You must remove what we cannot remove for you: the webhook and token in your Meta account (WhatsApp), the webhook in your payment gateway account, and the TikTok app authorisation.',
}

/** What confirming did to the paid renewal, in words; a renewal that could not be stopped says why and that billing may go on. */
function renewalSentence(context: DeletionNoticeContext): Bi {
  const { renewal_outcome: outcome, renewal_refusal: refusal } = context
  if (outcome === 'cancelled') return { ar: 'ألغينا تجديد اشتراكك المدفوع حتى لا تُفوتَر مرة أخرى. لا نرد مبالغ مدفوعة بسبب الحذف.', en: 'We cancelled the renewal of your paid subscription so you are not billed again. A deletion does not refund what you already paid.' }
  if (outcome === 'already_cancelled') return { ar: 'تجديد اشتراكك ملغى أصلًا.', en: 'Your subscription renewal was already cancelled.' }
  // A tenant another source feeds has its renewal parked: nothing to cancel there is not the free base.
  if (context.team_managed && outcome === 'not_cancellable' && refusal === 'nothing_to_cancel') return {
    ar: 'اشتراكك يديره فريق ليوان، فلا يوقفه طلب الحذف تلقائيًا. راسلنا إن أردت إيقافه أو كان لديك سؤال.',
    en: 'The LiwanOS team manages your subscription, so this request does not stop it by itself. Write to us to have it stopped or with any question.',
  }
  if (!renewalMayStillBill(outcome, refusal)) return { ar: 'مساحتك على القاعدة المجانية، فلا يوجد اشتراك مدفوع يتجدد.', en: 'Your workspace is on the free base, so there is no paid renewal.' }
  return {
    ar: `لم نوقف تجديد اشتراكك المدفوع لأن ${refusalWords(refusal, 'ar')}. لن نفتح فترة مدفوعة جديدة، لكن ما أُصدر من فواتير يبقى مستحقًا. راسلنا إن أردت إيقاف الاشتراك.`,
    en: `We did not stop your paid subscription from renewing because ${refusalWords(refusal, 'en')}. We will not open a new paid period, but invoices already issued stay due. Write to us if you want the subscription stopped.`,
  }
}

/** One deletion notice as mail content. Nothing has been deleted when any of these is sent but the last. */
export function tenantDeletionNotice(payload: DeletionNoticePayload, context: DeletionNoticeContext, daysLeft: number): MailContent {
  const on = context.due_on ?? ''
  const until = context.final_at ?? ''
  const withdraw = howToWithdraw(until)
  const name = context.name
  const en = englishWorkspaceName(name, context.origin ?? null, context.tenantHost ?? false)
  const days = { ar: daysText(daysLeft, 'ar'), en: daysText(daysLeft, 'en') }
  const hold = TENANT_DELETION_HOLD_HOURS, lastCall = TENANT_DELETION_LAST_CALL_HOURS
  const bodies: Record<DeletionNoticePayload['type'], { title: Bi; blocks: MailBlock[] }> = {
    requested: { title: { ar: 'رمز تأكيد حذف مساحة العمل', en: 'Workspace deletion code' }, blocks: [
      { type: 'p', ar: `طُلب حذف مساحة عمل ${name}. أدخل هذا الرمز مع اسم الشركة كما هو عندنا لتأكيد الطلب:`, en: `Deletion of the workspace ${en} was requested. Enter this code with the company name exactly as we hold it to confirm:` },
      { type: 'code', code: payload.code ?? '' },
      { type: 'note', ar: `يعمل ${countText(DELETION_CODE_TTL_MINUTES, 'minute', 'ar')} ومرة واحدة، ولا يبدأ شيء قبل إدخاله.`, en: `It works for ${countText(DELETION_CODE_TTL_MINUTES, 'minute', 'en')} and once; nothing starts before it is entered.` },
      { type: 'note', ar: 'إن لم يطلب أحد من فريقك ذلك فتجاهل الرسالة، وراسلنا إن شككت في الوصول إلى حسابك.', en: 'If nobody on your team asked for this, ignore the message, and write to us if you suspect someone has access to your account.' }] },
    confirmed: { title: { ar: 'جدولنا حذف مساحة العمل', en: 'Workspace deletion is scheduled' }, blocks: [
      { type: 'p', ar: `جدولنا حذف مساحة عمل ${name}. تنتهي مهلة السحب في ${on} وتتبعها مهلة أخيرة مدتها ${hold} ساعة. لم يُحذف شيء حتى الآن.`,
        en: `The workspace ${en} is scheduled for deletion. The withdrawal window ends on ${on}, followed by a final hold of ${hold} hours. Nothing has been deleted yet.` },
      block(WHAT_IS_DELETED), ...WHAT_REMAINS.map(block), block(renewalSentence(context)), block(AUTO_RENEW), block(withdraw)] },
    reminder: { title: { ar: 'تذكير: حذف مساحة العمل يقترب', en: 'Reminder: workspace deletion is near' }, blocks: [
      { type: 'p', ar: `تبقى ${days.ar} على نهاية مهلة سحب حذف مساحة عمل ${name}، وهي ${on}.`, en: `${days.en} left until the withdrawal window for deleting the workspace ${en} ends, on ${on}.` },
      block(WHAT_IS_DELETED), ...WHAT_REMAINS.map(block), block(withdraw)] },
    withdrawn: { title: { ar: 'سُحب طلب حذف مساحة العمل', en: 'Workspace deletion withdrawn' }, blocks: [
      { type: 'p', ar: `سُحب طلب حذف مساحة عمل ${name} ولن تُحذف.`, en: `The deletion of the workspace ${en} was withdrawn and it will not be deleted.` },
      ...(context.renewal_outcome === 'cancelled' ? [{ type: 'p', ar: 'لم نستأنف اشتراكك تلقائيًا: تجديده ما زال ملغى، فاستأنفه من صفحة الاشتراك إن أردت أن يتجدد.', en: 'We did not resume your subscription automatically: its renewal is still cancelled, so resume it from Subscription if you want it to renew.' } as const] : []),
      block(AUTO_RENEW_STAYS_OFF)] },
    due: { title: { ar: 'بدأت المهلة الأخيرة لحذف مساحة العمل', en: 'The final hold before deletion has started' }, blocks: [
      { type: 'p', ar: `انتهت مهلة سحب حذف مساحة عمل ${name} وبدأت مهلة أخيرة مدتها ${hold} ساعة تنتهي ${until} بتوقيت الرياض. مساحتك ما زالت تعمل ويمكنك سحب الطلب حتى ذلك الوقت.`,
        en: `The window for withdrawing the deletion of the workspace ${en} has ended and a final hold of ${hold} hours started; it ends ${until} Riyadh time. Your workspace still works and you can withdraw the request until then.` },
      { type: 'p', ar: 'بعد ذلك يبدأ الحذف وتتوقف مساحتك ولا يمكن سحب الطلب.', en: 'After that the deletion starts, your workspace stops and the request can no longer be withdrawn.' },
      block(WHAT_IS_DELETED), ...WHAT_REMAINS.map(block), block(withdraw), ...(payload.reason === 'restore' ? [block(RESTORE_REASON)] : [])] },
    last_call: { title: { ar: 'آخر فرصة لسحب حذف مساحة العمل', en: 'Last chance to withdraw the deletion' }, blocks: [
      { type: 'p', ar: `تبقت ${lastCall} ساعة على نهاية المهلة الأخيرة لحذف مساحة عمل ${name}، وهي ${until} بتوقيت الرياض. إن أردت الاحتفاظ بمساحتك فاسحب الطلب الآن.`,
        en: `${lastCall} hours are left in the final hold for deleting the workspace ${en}; it ends ${until} Riyadh time. If you want to keep your workspace, withdraw the request now.` },
      block(withdraw)] },
    hold_extended: { title: { ar: 'تغيّر موعد نهاية المهلة الأخيرة', en: 'The final hold end time changed' }, blocks: [
      { type: 'p', ar: `تأخّر وصول إشعار المهلة الأخيرة إليك، فمددنا مهلة حذف مساحة عمل ${name} لتكتمل مدتها. تنتهي الآن ${until} بتوقيت الرياض، ومساحتك تعمل ويمكنك سحب الطلب حتى ذلك الوقت.`,
        en: `Your final-hold notice reached you late, so we extended the hold for the workspace ${en} to give you its full length. It now ends ${until} Riyadh time; your workspace keeps working and you can withdraw the request until then.` },
      block(withdraw)] },
    deleting: { title: { ar: 'بدأ حذف مساحة العمل', en: 'Workspace deletion has started' }, blocks: [
      { type: 'p', ar: `بدأ حذف مساحة عمل ${name} وأوقفنا الوصول إليها. لم يعد بإمكانك سحب الطلب بنفسك.`, en: `The deletion of the workspace ${en} has started and access is stopped. You can no longer withdraw the request yourself.` },
      { type: 'p', ar: 'إن كان الحذف خطأً فراسلنا فورًا، فلا يمكننا التراجع بعد نقطة اللاعودة. سنرسل لك تأكيدًا عند الاكتمال.', en: 'If this is a mistake, write to us at once; we cannot undo it after the point of no return. We will send a confirmation when it is complete.' }] },
    deleted: { title: { ar: 'اكتمل حذف مساحة العمل', en: 'Workspace deletion is complete' }, blocks: [
      { type: 'p', ar: `حذفنا مساحة عمل ${name}: قاعدة البيانات والملفات والنسخ الاحتياطية الخاصة بها. ما يبقى بعد ذلك موضّح أدناه.`, en: `We have deleted the workspace ${en}: its database, its files and its backups. What remains after that is explained below.` },
      ...WHAT_REMAINS.map(block),
      block(cardsSentence(context.cards_unremoved ?? 0)), ...relaySentence(context.relay_skipped ?? false).map(block),
      { type: 'p', ar: 'نحتفظ بالفواتير وسجلات الدفع، وبسجل يثبت أن الحذف تم، وبسجل التجربة المجانية.', en: 'We keep invoices and payment records, the record that the deletion happened, and the free-trial record.' },
      block(CUSTOMER_OWNED), noteBlock({ ar: 'إن أردت العودة فراسلنا.', en: 'If you want to come back, write to us.' })] },
  }
  const body = bodies[payload.type]
  // The deleted workspace has no address left to open: its card is for every notice before the deletion completes.
  return { title: body.title, tag: { ar: 'حذف مساحة العمل', en: 'Workspace deletion' }, ...(payload.type === 'requested' ? { subjectPrefix: payload.code } : {}),
    blocks: [...body.blocks, ...(payload.type === 'deleted' ? [] : workspaceCard(name, context.origin ?? null))] }
}

/**
 * Queues the reminder for each confirmed request: the nearest threshold of TENANT_DELETION_REMINDER_DAYS that is not yet behind it, once.
 * After a worker outage the thresholds it missed are skipped, never sent late in a batch. Days are counted on the database clock in the business zone.
 */
async function queueReminders(pool: Pool): Promise<void> {
  const rows = (await pool.query(`SELECT id,((due_at AT TIME ZONE '${BUSINESS_TIME_ZONE}')::date - (now() AT TIME ZONE '${BUSINESS_TIME_ZONE}')::date)::int AS days_left
    FROM tenant_deletion_requests WHERE state='confirmed'`)).rows as { id: string; days_left: number }[]
  for (const row of rows) {
    const threshold = [...TENANT_DELETION_REMINDER_DAYS].sort((a, b) => a - b).find(days => row.days_left <= days)
    if (threshold === undefined || row.days_left < 1) continue
    await enqueueOutbox(pool, { kind: TENANT_DELETION_NOTICE_KIND, aggregate_id: row.id, dedupe_key: `reminder:${row.id}:${threshold}`,
      payload: { type: 'reminder', request_id: row.id, days: threshold } satisfies DeletionNoticePayload })
  }
}

/** The recipient and wording context when the request is still in the state the notice is about; undefined when it moved on and the notice is stale. */
async function liveContext(pool: Pool, payload: DeletionNoticePayload): Promise<(DeletionNoticeContext & { customer_id: string; admin_login: string | null; days_left: number }) | undefined> {
  const row = (await pool.query(`SELECT r.state,r.code_seq,(r.code_expires_at > now()) AS code_live,r.renewal_outcome,r.renewal_refusal,c.name,c.id AS customer_id,c.admin_login,
      NOT ${billingFedSql('c')} AS team_managed,
      (r.due_at AT TIME ZONE '${BUSINESS_TIME_ZONE}')::date::text AS due_on,
      COALESCE((SELECT (s.evidence->>'unremoved')::int FROM tenant_deletion_steps s WHERE s.request_id=r.id AND s.step='delete_cards'),0) AS cards_unremoved,
      EXISTS (SELECT 1 FROM tenant_deletion_steps s WHERE s.request_id=r.id AND s.step='unbind_relay' AND s.state='skipped') AS relay_skipped,
      to_char(COALESCE(r.hold_until, r.due_at + make_interval(hours => $2)) AT TIME ZONE '${BUSINESS_TIME_ZONE}','YYYY-MM-DD HH24:MI') AS final_at,((r.due_at AT TIME ZONE '${BUSINESS_TIME_ZONE}')::date - (now() AT TIME ZONE '${BUSINESS_TIME_ZONE}')::date)::int AS days_left
    FROM tenant_deletion_requests r JOIN customers c ON c.id=r.customer_id WHERE r.id=$1`, [payload.request_id, TENANT_DELETION_HOLD_HOURS])).rows[0]
  if (!row) return undefined
  const live = {
    requested: row.state === 'requested' && row.code_seq === payload.seq && row.code_live === true,
    confirmed: ['confirmed', 'due'].includes(row.state),
    reminder: row.state === 'confirmed',
    withdrawn: row.state === 'withdrawn',
    due: ['due', 'deleting'].includes(row.state),
    last_call: row.state === 'due',
    hold_extended: row.state === 'due',
    deleting: row.state === 'deleting',
    deleted: row.state === 'deleted',
  }[payload.type]
  return live ? { name: row.name, customer_id: row.customer_id, admin_login: row.admin_login, due_on: row.due_on, final_at: row.final_at, cards_unremoved: row.cards_unremoved, relay_skipped: row.relay_skipped, team_managed: row.team_managed, days_left: row.days_left, renewal_outcome: row.renewal_outcome, renewal_refusal: row.renewal_refusal } : undefined
}

/**
 * Sends every pending deletion notice to the customer's address on record, Arabic then English, each once. A row is leased so two
 * workers send it once and is checked against the live request just before sending: a code mail for a request that moved on, or a
 * reminder for a withdrawn one, is closed. The emailed code is scrubbed from the row as soon as it is handled.
 */
export async function sendTenantDeletionNotices(pool: Pool, input: { mail: MailAdapter; returnOrigin?: ReturnOrigin; signal?: AbortSignal }): Promise<number> {
  if (input.signal?.aborted) return 0
  await queueReminders(pool)
  const rows = (await pool.query(`SELECT id,payload FROM commercial_outbox WHERE kind=$1 AND status='pending' AND next_attempt_at <= now() ORDER BY created_at,id LIMIT 50`,
    [TENANT_DELETION_NOTICE_KIND])).rows as { id: string; payload: DeletionNoticePayload }[]
  let sent = 0
  for (const row of rows) {
    if (input.signal?.aborted) return sent
    if (!await leaseOutboxRow(pool, row.id)) continue
    try {
      const context = await liveContext(pool, row.payload)
      if (!context) { await closeWithoutCode(pool, row.id); continue }
      if (!context.admin_login) { await failOutbox(pool, row.id, 'no_recipient'); await scrubCode(pool, row.id); continue }
      const origin = await workspaceOrigin(input.returnOrigin, context.customer_id)
      const notice = tenantDeletionNotice(row.payload, { ...context, origin, tenantHost: isTenantHost(input.returnOrigin, origin) }, context.days_left)
      await sendMail(input.mail, { to: context.admin_login, message_id: `tenant-deletion-${row.id}@liwan`, content: notice })
      await closeDelivered(pool, row.id)
      sent++
    } catch (error) { await deferOutbox(pool, row.id, error instanceof Error ? error.message.slice(0, 200) : 'tenant_deletion_notice_failed') }
  }
  return sent
}

/** A notice the customer's mailbox accepted: closed and marked delivered. A notice closed any other way (stale, no recipient) is never `delivered`. */
/** One statement: a crash can never leave a notice done but not marked delivered. */
async function closeDelivered(pool: Pool, id: string) { await pool.query(`UPDATE commercial_outbox SET status='done',processed_at=now(),payload=(payload - 'code') || '{"delivered":true}'::jsonb WHERE id=$1 AND status='pending'`, [id]) }
const scrubCode = (pool: Pool, id: string) => pool.query(`UPDATE commercial_outbox SET payload = payload - 'code' WHERE id=$1`, [id])
async function closeWithoutCode(pool: Pool, id: string) { await completeOutbox(pool, id); await scrubCode(pool, id) }
