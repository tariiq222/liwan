import type { Pool } from 'pg'
import { addCadence, cardExpired, cardLastValidDate, daysBetween, riyadhDate, type Cadence, type TransferRejectionReason } from '@liwan/commercial-contracts'
import type { MailAdapter } from './mail-adapter.js'
import { sendMail, type MailBlock, type MailContent } from './mail-layout.js'
import { completeOutbox, deferOutbox, enqueueOutbox, failOutbox, leaseOutboxRow } from './outbox.js'
import { billingSettings } from './billing-settings.js'
import { collectsFirstPeriodSql } from './first-period.js'
import { CARD_EXPIRY_NOTICE_DAYS, RENEWAL_NOTICE_DAYS, SUSPENSION_NOTICE_DAYS, chargeDueOn } from './notice-timings.js'
import { MIN_CHARGE_MINOR } from './payment-adapter.js'
import { invoiceDueSql, invoiceHeldSql, invoiceStopsSql, transferRejectedSql } from './invoice-due.js'
import { renewalOutlook, type RenewalOutlook } from './scheduled-fit.js'
import { topupInvoiceSql } from './topup-order.js'
import { workspaceCard, workspaceOrigin, type ReturnOrigin } from './return-origin.js'

export const BILLING_NOTICE_KIND = 'billing.notice'
export type BillingNoticeType = 'renewal_upcoming' | 'overdue' | 'suspension_warning' | 'suspended' | 'payment_received' | 'payment_refunded' | 'card_charge_failed' | 'card_charge_skipped' | 'card_expiring' | 'transfer_rejected' | 'agreement_deferred'
/** Why an automatic charge that was promised, or due, cannot be made: the invoice is paid by hand. */
export type SkipReason = 'card_unusable' | 'plan_not_allowed' | 'amount_below_minimum' | 'charge_refused'
export type Money = { minor: number; currency: string; exponent: number }
/** Why a scheduled agreement waits: the limit the workspace is above when it is known. `above_limit` is false when the workspace refused it for another reason. */
export type DeferredNotice = { above_limit: boolean; limit: { key: string; used: number; agreed: number } | null }
type Payload = { type: BillingNoticeType; subscription_id: string; invoice_id?: string; renewal_on?: string; grace_ends_on?: string; amount?: Money
  /** `card_charge_failed`: whether the decline is one a later try can pass (the next try itself is worked out when the notice is sent). */
  decline?: 'soft' | 'hard'
  /** `card_charge_skipped`: why no automatic charge is made. */
  skip_reason?: SkipReason
  /** `transfer_rejected`: why finance refused the transfer recorded for the invoice. */
  rejection_reason?: TransferRejectionReason
  /** `card_expiring`: the saved card the notice is about, and the last day it is valid. */
  payment_method_id?: string; expires_on?: string
  /** `agreement_deferred`: why the new agreement did not start; `amount` is what the renewal asks for instead. */
  deferred?: DeferredNotice
 }

/**
 * Queues one billing notice. The dedupe key names the event (the invoice, the renewal date, the grace end and the
 * threshold), so a re-run, a restart or a late scan never queues the same notice twice. Callers that change a state pass
 * their own transaction so the notice cannot be missed.
 */
export async function enqueueBillingNotice(client: Parameters<typeof enqueueOutbox>[0], dedupe: string, payload: Payload): Promise<boolean> {
  return enqueueOutbox(client, { kind: BILLING_NOTICE_KIND, aggregate_id: payload.subscription_id, dedupe_key: dedupe, payload })
}

/** The tightest threshold already reached, so a scan that ran late sends one notice rather than every missed one. */
const reached = (thresholds: readonly number[], daysLeft: number) => thresholds.filter(days => daysLeft <= days).sort((a, b) => a - b)[0]

/**
 * Queues the notices that depend on the calendar: a renewal that is coming, a saved card that is about to expire and a suspension that is coming. The
 * threshold is the dedupe key, so each is queued once per renewal date or grace end. Notices that follow a state
 * change (overdue, suspended, payment received) are queued by the code that makes the change.
 */
export async function queueScheduledBillingNotices(pool: Pool, now: Date): Promise<number> {
  const today = riyadhDate(now)
  let queued = 0
  const upcoming = (await pool.query(`SELECT s.id,s.renewal_at::text AS renewal_on,sr.snapshot->'cadence' AS cadence
    FROM subscriptions s JOIN subscription_revisions sr ON sr.id=s.applied_revision_id
    WHERE s.state='active' AND NOT s.manual_suspension AND s.renewal_at IS NOT NULL AND s.renewal_at <= $1::date + $2::int
    AND s.cancel_requested_at IS NULL ORDER BY s.id`, [today, Math.max(...RENEWAL_NOTICE_DAYS)])).rows
  for (const row of upcoming) {
    const daysLeft = daysBetween(today, row.renewal_on)
    if (daysLeft < 1) continue
    const cadenceDays = daysBetween(row.renewal_on, addCadence(row.renewal_on, row.cadence as Cadence, 1))
    const threshold = reached(RENEWAL_NOTICE_DAYS.filter(days => days < cadenceDays), daysLeft)
    if (threshold === undefined || !((await renewalOutlook(pool, row.id, now))!.amount.minor > 0)) continue
    if (await enqueueBillingNotice(pool, `renewal_upcoming:${row.id}:${row.renewal_on}:${threshold}`,
      { type: 'renewal_upcoming', subscription_id: row.id, renewal_on: row.renewal_on })) queued++
  }
  const cards = (await pool.query(`SELECT s.id AS subscription_id,m.id AS payment_method_id,m.exp_month,m.exp_year FROM subscriptions s
    JOIN payment_methods m ON m.customer_id=s.customer_id AND m.is_default AND m.status='active'
    WHERE s.state IN ('active','past_due') AND NOT s.manual_suspension AND s.auto_renew_enabled AND s.cancel_requested_at IS NULL ORDER BY s.id`)).rows
  for (const card of cards) {
    const expiresOn = cardLastValidDate(card)
    const daysLeft = daysBetween(today, expiresOn)
    if (daysLeft < 0) continue
    const threshold = reached(CARD_EXPIRY_NOTICE_DAYS, daysLeft)
    if (threshold !== undefined && await enqueueBillingNotice(pool, `card_expiring:${card.payment_method_id}:${threshold}`,
      { type: 'card_expiring', subscription_id: card.subscription_id, payment_method_id: card.payment_method_id, expires_on: expiresOn })) queued++
  }
  const { auto_suspend } = await billingSettings(pool)
  const ending = !auto_suspend ? [] : (await pool.query(`SELECT s.id,s.grace_ends_at,(SELECT min(GREATEST(i.due_at,s.trial_ends_at)) FROM invoices i
      WHERE i.subscription_id=s.id AND i.status='issued' AND NOT ${invoiceHeldSql('i.id')} AND NOT ${topupInvoiceSql('i.id')}) AS late_since FROM subscriptions s
    WHERE s.state='past_due' AND NOT s.manual_suspension AND s.grace_ends_at IS NOT NULL
    AND NOT ${graceHeldSql('s.id')} ORDER BY s.id`)).rows
  for (const row of ending) {
    const graceEnds = riyadhDate(new Date(row.grace_ends_at))
    const daysLeft = daysBetween(today, graceEnds)
    if (daysLeft < 1) continue
    // The time this customer was given, the extra days of a rejected transfer included, whatever the settings say since.
    const given = row.late_since ? daysBetween(riyadhDate(new Date(row.late_since)), graceEnds) : 0
    const threshold = reached(SUSPENSION_NOTICE_DAYS.filter(days => days < given), daysLeft)
    if (threshold !== undefined && await enqueueBillingNotice(pool, `suspension_warning:${row.id}:${graceEnds}:${threshold}`,
      { type: 'suspension_warning', subscription_id: row.id, grace_ends_on: graceEnds })) queued++
  }
  return queued
}

/** An amount in the notice's language: Arabic names the riyal in words customers read ("ر.س."), other currencies keep their code. */
export function formatMoney(m: Money, language: 'ar' | 'en'): string {
  const amount = (m.minor / 10 ** m.exponent).toFixed(m.exponent)
  return `${amount} ${language === 'ar' && m.currency === 'SAR' ? 'ر.س.' : m.currency}`
}

/** Which Arabic noun form a count takes: its own words for 0, 1 and 2; the plural for 3-10; the accusative singular for 11-99; and for a hundred
 * or more the remainder decides (a round hundred and a remainder of 1 or 2 take the genitive singular, 3-10 the plural, 11-99 the accusative). */
function arabicForm(count: number): 'zero' | 'one' | 'two' | 'few' | 'acc' | 'gen' {
  if (count === 0) return 'zero'
  if (count === 1) return 'one'
  if (count === 2) return 'two'
  const rest = count % 100
  if (rest === 0 || (count > 100 && rest <= 2)) return 'gen'
  return rest >= 3 && rest <= 10 ? 'few' : 'acc'
}

/** The unit words of a counted noun. Arabic: zero, one, two, plural (3-10), accusative singular (11-99), genitive singular (100, 101, 102, 200...). */
const COUNTED = {
  day: { ar: { zero: 'أقل من يوم', one: 'يوم واحد', two: 'يومان', few: 'أيام', acc: 'يومًا', gen: 'يوم' }, en: ['day', 'days'], enZero: 'less than a day' },
  minute: { ar: { zero: 'أقل من دقيقة', one: 'دقيقة واحدة', two: 'دقيقتان', few: 'دقائق', acc: 'دقيقة', gen: 'دقيقة' }, en: ['minute', 'minutes'], enZero: 'less than a minute' },
} as const

/** "1 day" / "2 days" / "N days" and its Arabic forms: يوم واحد، يومان، 3 أيام، 14 يومًا، 100 يوم. */
export function countText(count: number, unit: keyof typeof COUNTED, language: 'ar' | 'en'): string {
  const words = COUNTED[unit]
  if (language === 'en') return count === 0 ? words.enZero : `${count} ${words.en[count === 1 ? 0 : 1]}`
  const form = arabicForm(count)
  return form === 'zero' || form === 'one' || form === 'two' ? words.ar[form] : `${count} ${words.ar[form]}`
}
export const daysText = (days: number, language: 'ar' | 'en'): string => countText(days, 'day', language)

/** What a notice may say about the saved card: its brand and last four digits, never more. */
export type NoticeCard = { brand: string; last_four: string }
/** What the notice needs beyond its payload, read from the live rows when it is sent. */
export type NoticeInvoice = { number: string | null; period_start: string; period_end: string; subtotal: Money; tax: Money; total: Money }
export type NoticeFacts = { autoSuspend: boolean; origin: string | null; name: string | null; autoRenewCard: NoticeCard | null; card: NoticeCard | null; renewalAmount: Money | null
  /** Whether a new agreement waits for the renewal day, so that amount may not be the one paid so far. */
  agreementWaits: boolean
  /** The limit of that agreement the customer is above now. The amount is then the running agreement's. */
  aboveLimit: { key: string; used: number; agreed: number } | null
  /** The day of the next automatic try, only while one can still happen before the subscription is suspended. */
  retryOn: string | null
  /** Automatic renewal is on but the renewal cannot be charged to the card, and why. */
  autoRenewBlocked: SkipReason | null
  /** The invoice the notice is about, read live when it is sent (`payment_received` names its number, period and amounts). */
  invoice: NoticeInvoice | null
  /** The day the invoice falls due, read live when it is sent. */
  dueOn: string | null
  /** Whether that invoice asks for an AI balance alone: left unpaid it is cancelled, and the workspace goes on. */
  topup: boolean }
const NO_FACTS: NoticeFacts = { autoSuspend: true, origin: null, name: null, autoRenewCard: null, card: null, renewalAmount: null, agreementWaits: false, aboveLimit: null, retryOn: null, autoRenewBlocked: null, invoice: null, dueOn: null, topup: false }
const SKIP_WORDS: Record<SkipReason, { ar: string; en: string }> = {
  card_unusable: { ar: 'بطاقتك المحفوظة لا يمكن خصمها (منتهية أو غير صالحة أو غير مدعومة عند مزود الدفع الحالي)', en: 'your saved card cannot be charged (expired, not valid or not supported by the current payment provider)' },
  plan_not_allowed: { ar: 'التجديد التلقائي غير متاح الآن', en: 'automatic renewal is not available now' },
  amount_below_minimum: { ar: 'قيمة الفاتورة أقل من الحد الأدنى للدفع بالبطاقة', en: 'the invoice is below the minimum for a card payment' },
  charge_refused: { ar: 'رفض مزود الدفع طلب الخصم نفسه', en: 'the payment provider refused the charge request itself' },
}
const REJECTION_WORDS: Record<TransferRejectionReason, { ar: string; en: string }> = {
  not_received: { ar: 'لم يصل المبلغ إلى حسابنا', en: 'the amount did not reach our account' },
  amount_mismatch: { ar: 'المبلغ المحوّل لا يطابق قيمة الفاتورة', en: 'the transferred amount does not match the invoice' },
  receipt_invalid: { ar: 'إيصال التحويل غير واضح أو غير صالح', en: 'the transfer receipt is unclear or not valid' },
  wrong_account: { ar: 'التحويل ذهب إلى حساب آخر غير حسابنا', en: 'the transfer went to an account that is not ours' },
  duplicate: { ar: 'هذا التحويل مسجّل لفاتورة أخرى', en: 'this transfer is already recorded for another invoice' },
}
const LIMIT_WORDS: Record<string, { ar: string; en: string }> = {
  'users.limit': { ar: 'عدد المستخدمين', en: 'users' },
  'storage.limit_mb': { ar: 'مساحة التخزين بالميجابايت', en: 'storage in megabytes' },
  'branches.extra_limit': { ar: 'عدد الفروع الإضافية', en: 'extra branches' },
}
/** Why the new agreement did not start, in the customer's words. */
function deferredReason({ above_limit, limit }: DeferredNotice): MailBlock {
  const words = limit && LIMIT_WORDS[limit.key]
  if (limit && words) return { type: 'p', ar: `لم يبدأ اتفاقك الجديد في موعد التجديد لأن استخدامك أعلى من حدوده. ${words.ar}: لديك ${limit.used}، والاتفاق الجديد يسمح بـ ${limit.agreed}.`,
    en: `Your new agreement did not start on the renewal day because you use more than it allows. For ${words.en} you have ${limit.used} and the new agreement allows ${limit.agreed}.` }
  return above_limit
    ? { type: 'p', ar: 'لم يبدأ اتفاقك الجديد في موعد التجديد لأن استخدامك أعلى من حدوده.', en: 'Your new agreement did not start on the renewal day because you use more than it allows.' }
    : { type: 'p', ar: 'لم نتمكن من تطبيق اتفاقك الجديد على مساحة عملك في موعد التجديد.', en: 'We could not apply your new agreement to your workspace on the renewal day.' }
}
/** What the renewal costs while the customer is above the new agreement, and what would start it. It names one amount: the one charged if nothing changes. */
function aboveUsageNotice({ key, used, agreed }: { key: string; used: number; agreed: number }, amount: Money): MailBlock {
  const words = LIMIT_WORDS[key]
  return { type: 'p', ar: `استخدامك (${words ? `${words.ar}: ` : ''}${used}) أعلى مما يسمح به اتفاقك الجديد (${agreed})، فإن بقي كذلك تكون فاتورة التجديد ${formatMoney(amount, 'ar')} حسب اتفاقك الحالي. يبدأ الاتفاق الجديد في ذلك اليوم إذا صار استخدامك ضمن حدوده.`,
    en: `Your usage (${words ? `${words.en}: ` : ''}${used}) is above what your new agreement allows (${agreed}); if it stays so, the renewal invoice is ${formatMoney(amount, 'en')}, as in your current agreement. The new agreement starts that day once your usage fits it.` }
}
const cardText = (card: NoticeCard, language: 'ar' | 'en') => language === 'ar' ? `بطاقة ${card.brand} المنتهية بـ ${card.last_four}` : `your ${card.brand} card ending ${card.last_four}`

/** The receipt of a paid invoice: its number, the period it covers and the amounts. */
function receiptFacts(invoice: NoticeInvoice): MailBlock {
  return { type: 'facts', rows: [
    ...(invoice.number ? [{ ar: 'رقم الفاتورة', en: 'Invoice', value: invoice.number }] : []),
    { ar: 'الفترة', en: 'Period', value: `${invoice.period_start} → ${invoice.period_end}` },
    { ar: 'قبل الضريبة', en: 'Before tax', value: formatMoney(invoice.subtotal, 'en') },
    { ar: 'الضريبة', en: 'Tax', value: formatMoney(invoice.tax, 'en') },
    { ar: 'الإجمالي', en: 'Total', value: formatMoney(invoice.total, 'en') },
  ] }
}

const SUBSCRIPTION_PAGE = { ar: 'صفحة الاشتراك', en: 'Subscription' } as const

/**
 * One notice as mail content; `origin` is the customer's workspace when it is known: the mail shows its card and a button to its
 * subscription page. `autoRenewCard` is the card an automatic renewal will charge, set only while automatic renewal is on and a card can be charged.
 */
export function billingNotice(payload: Payload, daysLeft: number, facts: Partial<NoticeFacts> = {}): MailContent {
  const { autoSuspend, origin, name, autoRenewCard, card, renewalAmount, agreementWaits, aboveLimit, retryOn, autoRenewBlocked, invoice, dueOn, topup } = { ...NO_FACTS, ...facts }
  const days = { ar: daysText(daysLeft, 'ar'), en: daysText(daysLeft, 'en') }
  const p = (ar: string, en: string): MailBlock => ({ type: 'p', ar, en })
  const payYourself = p('ادفع فاتورة التجديد بنفسك من صفحة الاشتراك بعد صدورها في ذلك اليوم.', 'Pay the renewal invoice yourself from Subscription once it is issued that day.')
  const payEach = p('ادفع كل فاتورة من صفحة الاشتراك عند وصولها.', 'Pay each invoice from Subscription when it arrives.')
  const bodies: Record<BillingNoticeType, { title: { ar: string; en: string }; blocks: MailBlock[] }> = {
    renewal_upcoming: { title: { ar: 'اشتراكك يتجدد قريبًا', en: 'Your subscription renews soon' }, blocks: [
      p(`يتجدد اشتراكك في ${payload.renewal_on} (بعد ${days.ar}).`, `Your subscription renews on ${payload.renewal_on} (in ${days.en}).`),
      ...(aboveLimit && renewalAmount ? [aboveUsageNotice(aboveLimit, renewalAmount)] : agreementWaits && renewalAmount ? [p(`يبدأ اتفاقك الجديد في ذلك اليوم، وتصبح قيمة فاتورة التجديد ${formatMoney(renewalAmount, 'ar')}.`, `Your new agreement starts that day, and the renewal invoice becomes ${formatMoney(renewalAmount, 'en')}.`)] : []),
      ...(autoRenewCard
        ? [p(`تصدر فاتورة التجديد في ذلك اليوم ونخصم ${renewalAmount ? formatMoney(renewalAmount, 'ar') : 'قيمتها'} تلقائيًا من ${cardText(autoRenewCard, 'ar')}. لإيقاف التجديد التلقائي أو تغيير البطاقة افتح صفحة الاشتراك.`,
            `The renewal invoice is issued that day and ${renewalAmount ? formatMoney(renewalAmount, 'en') : 'its total'} is charged automatically to ${cardText(autoRenewCard, 'en')}. To stop automatic renewal or change the card, open Subscription.`)]
        : autoRenewBlocked
          ? [p(`لن نخصم فاتورة التجديد تلقائيًا لأن ${SKIP_WORDS[autoRenewBlocked].ar}.`, `We will not charge the renewal invoice automatically because ${SKIP_WORDS[autoRenewBlocked].en}.`), autoRenewBlocked === 'plan_not_allowed' ? payEach : payYourself]
          : [p('التجديد التلقائي غير مفعّل.', 'Automatic renewal is off.'), payYourself])] },
    card_charge_skipped: { title: { ar: 'ادفع فاتورة اشتراكك بنفسك', en: 'Pay your subscription invoice yourself' }, blocks: [
      p(`لن نخصم فاتورة التجديد من بطاقتك تلقائيًا لأن ${SKIP_WORDS[payload.skip_reason ?? 'card_unusable'].ar}.`, `We will not charge the renewal invoice to your card automatically because ${SKIP_WORDS[payload.skip_reason ?? 'card_unusable'].en}.`),
      payload.skip_reason === 'plan_not_allowed' ? payEach : p('ادفعها ببطاقة أو بتحويل بنكي من صفحة الاشتراك.', 'Pay it with a card or a bank transfer from Subscription.')] },
    card_charge_failed: { title: { ar: 'تعذّر خصم تجديد اشتراكك', en: 'We could not charge your renewal' }, blocks: [
      p(`لم ننجح في خصم فاتورة التجديد${card ? ` من ${cardText(card, 'ar')}` : ''}. ${retryOn ? `سنعيد المحاولة تلقائيًا في ${retryOn}.` : 'لن نعيد المحاولة تلقائيًا.'}`,
        `We could not charge the renewal invoice${card ? ` to ${cardText(card, 'en')}` : ''}. ${retryOn ? `We try again automatically on ${retryOn}.` : 'We will not try again automatically.'}`),
      p('يمكنك الدفع الآن ببطاقة أخرى أو بتحويل بنكي من صفحة الاشتراك.', 'You can pay now with another card or a bank transfer from Subscription.')] },
    card_expiring: { title: { ar: 'بطاقتك المحفوظة ستنتهي قريبًا', en: 'Your saved card expires soon' }, blocks: [
      p(`${card ? cardText(card, 'ar') : 'بطاقتك المحفوظة'} صالحة حتى ${payload.expires_on} (بعد ${days.ar}). بعد ذلك لا نستطيع خصم التجديد منها.`,
        `${card ? cardText(card, 'en') : 'Your saved card'} is valid until ${payload.expires_on} (in ${days.en}). After that we cannot charge the renewal to it.`),
      p('ادفع فاتورة ببطاقة جديدة من صفحة الاشتراك لحفظها بدلها.', 'Pay an invoice with a new card from Subscription to save it in its place.')] },
    overdue: { title: { ar: 'فاتورة اشتراكك لم تُسدَّد', en: 'Your subscription invoice is unpaid' }, blocks: autoSuspend
      ? [p('لم نستلم دفعة فاتورتك في موعدها.', 'We have not received payment for your invoice.'),
         p(`ادفعها قبل ${payload.grace_ends_on} لتبقى الكتابة متاحة، وإلا يُعلَّق الاشتراك وتصبح مساحة العمل للقراءة والتصدير فقط.`,
           `Pay it before ${payload.grace_ends_on} to keep editing. Otherwise the subscription is suspended and your workspace becomes read-only.`)]
      : [p('لم نستلم دفعة فاتورتك في موعدها. ادفعها في أقرب وقت من صفحة الاشتراك.', 'We have not received payment for your invoice. Please pay it as soon as possible from Subscription.')] },
    suspension_warning: { title: { ar: 'مساحة عملك ستصبح للقراءة فقط قريبًا', en: 'Your workspace turns read-only soon' }, blocks: [
      p(`إن بقيت الفاتورة دون سداد يُعلَّق اشتراكك في ${payload.grace_ends_on} (بعد ${days.ar})، وتصبح مساحة العمل للقراءة والتصدير فقط.`,
        `If the invoice stays unpaid, your subscription is suspended on ${payload.grace_ends_on} (in ${days.en}) and your workspace becomes read-only: view and export only.`),
      p('ادفعها من صفحة الاشتراك لإبقاء الكتابة متاحة.', 'Pay it from Subscription to keep editing.')] },
    suspended: { title: { ar: 'عُلِّق اشتراكك', en: 'Your subscription is suspended' }, blocks: [
      p('عُلِّق اشتراكك بسبب فاتورة لم تُسدَّد، فصارت مساحة العمل للقراءة والتصدير فقط.', 'Your subscription is suspended because an invoice is unpaid, so your workspace is read-only: view and export only.'),
      p('ادفعها من صفحة الاشتراك وتعود الكتابة تلقائيًا بعد وصول الدفعة.', 'Pay it from Subscription and editing returns automatically once the payment arrives.')] },
    payment_received: { title: { ar: 'استلمنا دفعتك', en: 'We received your payment' }, blocks: [
      p(`شكرًا لك. استلمنا دفعتك${payload.amount ? ` بقيمة ${formatMoney(payload.amount, 'ar')}` : ''}.`, `Thank you. We received your payment${payload.amount ? ` of ${formatMoney(payload.amount, 'en')}` : ''}.`),
      ...(invoice ? [receiptFacts(invoice)] : [])] },
    transfer_rejected: { title: { ar: 'لم نتمكن من تأكيد تحويلك البنكي', en: 'We could not confirm your bank transfer' }, blocks: [
      p(`لم نؤكد التحويل لأن ${REJECTION_WORDS[payload.rejection_reason ?? 'not_received'].ar}.`, `We did not confirm the transfer because ${REJECTION_WORDS[payload.rejection_reason ?? 'not_received'].en}.`),
      ...(invoice && topup ? (dueOn ? [p(`ما زال بإمكانك دفع ${formatMoney(invoice.total, 'ar')} حتى ${dueOn} للحصول على الرصيد، ويُلغى الطلب بعد هذا اليوم.`, `You can still pay ${formatMoney(invoice.total, 'en')} until ${dueOn} to get the balance; after that day the top-up is cancelled.`)] : [])
        : invoice && dueOn ? [p(`ادفع ${formatMoney(invoice.total, 'ar')} قبل نهاية المهلة في ${dueOn} لتبقى مساحة العمل متاحة للكتابة.`, `Pay ${formatMoney(invoice.total, 'en')} by ${dueOn} to keep editing in your workspace.`)]
        : invoice ? [p(`فات موعد الاستحقاق. ادفع ${formatMoney(invoice.total, 'ar')} الآن.`, `The due date has passed. Pay ${formatMoney(invoice.total, 'en')} now.`)] : []),
      ...(autoRenewCard ? [p(`التجديد التلقائي مفعّل، وقد نخصم الفاتورة من ${cardText(autoRenewCard, 'ar')}.`, `Automatic renewal is on, so the invoice may be charged to ${cardText(autoRenewCard, 'en')}.`)] : []),
      ...(origin && payload.invoice_id ? [{ type: 'button', ar: 'ادفع الفاتورة', en: 'Pay the invoice', url: `${origin}/subscription/invoices/${payload.invoice_id}` } as const] : [])] },
    agreement_deferred: { title: { ar: 'اتفاقك الجديد لم يبدأ بعد', en: 'Your new agreement has not started yet' }, blocks: [
      ...(payload.deferred ? [deferredReason(payload.deferred)] : []),
      ...(payload.amount ? [p(`قيمة فاتورة هذا التجديد ${formatMoney(payload.amount, 'ar')} حسب اتفاقك الحالي.`, `This renewal invoice is ${formatMoney(payload.amount, 'en')}, as in your current agreement.`)] : []),
      p('يبقى الاتفاق الجديد بانتظار التجديد القادم، ويبدأ فيه إذا كان استخدامك ضمن حدوده.', 'The new agreement waits for the next renewal and starts then if your usage fits it.')] },
    payment_refunded: { title: { ar: 'استرددنا دفعتك', en: 'Your payment was refunded' }, blocks: [
      p(`سجّلنا استرداد دفعتك${payload.amount ? ` بقيمة ${formatMoney(payload.amount, 'ar')}` : ''}.`, `We recorded a refund of your payment${payload.amount ? ` of ${formatMoney(payload.amount, 'en')}` : ''}.`)] },
  }
  const body = bodies[payload.type]
  return { title: body.title, tag: { ar: 'الاشتراك', en: 'Subscription' },
    blocks: [...body.blocks, ...(origin && payload.type !== 'transfer_rejected' ? [{ type: 'button', ar: SUBSCRIPTION_PAGE.ar, en: SUBSCRIPTION_PAGE.en, url: `${origin}/subscription` } as const] : []), ...workspaceCard(name, origin)] }
}

/** Whether the running grace leads nowhere now: every overdue invoice of the subscription is held by the review of its transfer. A top-up has no part in it. */
const graceHeldSql = (subscriptionId: string) => `(SELECT COALESCE(bool_and(${invoiceHeldSql('gi.id')}),false) FROM invoices gi WHERE gi.subscription_id=${subscriptionId} AND gi.status='issued' AND ${invoiceDueSql('gi')} < now() AND NOT ${topupInvoiceSql('gi.id')})`

type Context = { customer_id: string; customer_name: string; invoice: { number: string | null; period_start: string; period_end: string; subtotal_minor: string; tax_minor: string; total_minor: string; currency: string; exponent: number } | null; admin_login: string | null; state: string; manual_suspension: boolean; renewal_on: string | null; grace_ends_at: Date | null
  outlook: RenewalOutlook | null; auto_suspend: boolean; auto_renew_allowed: boolean; held: boolean; never_opened: boolean; topup: boolean; invoice_status: string | null; invoice_issued_at: Date | null; invoice_due_at: Date | null; invoice_stops_at: Date | null; transfer_rejected: boolean
  saved_attempts: number; auto_renew: boolean; charges_invoice: boolean
  card_id: string | null; card_provider: string | null; card_mode: string | null; card_brand: string | null; card_last_four: string | null; card_exp_month: number | null; card_exp_year: number | null }

async function contextOf(pool: Pool, payload: Payload, now: Date): Promise<Context | undefined> {
  const row = (await pool.query(`SELECT c.id AS customer_id,c.name AS customer_name,c.admin_login,s.state,s.manual_suspension,s.renewal_at::text AS renewal_on,s.grace_ends_at,
      b.auto_suspend,b.auto_renew_allowed,CASE WHEN $2::uuid IS NULL THEN ${graceHeldSql('s.id')} ELSE ${invoiceHeldSql('$2::uuid')} END AS held,
      EXISTS (SELECT 1 FROM invoices ri JOIN orders ro ON ro.id=ri.order_id WHERE ri.id=$2::uuid AND ro.kind='new' AND ro.fulfillment_state<>'applied') AS never_opened,
      ${topupInvoiceSql('$2::uuid')} AS topup,(SELECT i.status FROM invoices i WHERE i.id=$2::uuid) AS invoice_status,(SELECT i.created_at FROM invoices i WHERE i.id=$2::uuid) AS invoice_issued_at,
      (SELECT ${invoiceDueSql('i')} FROM invoices i WHERE i.id=$2::uuid) AS invoice_due_at,
      (SELECT ${invoiceStopsSql('i', 's')} FROM invoices i WHERE i.id=$2::uuid) AS invoice_stops_at,${transferRejectedSql('$2::uuid')} AS transfer_rejected,
      (SELECT json_build_object('number',i.number,'period_start',i.period_start::text,'period_end',i.period_end::text,'subtotal_minor',i.subtotal_minor,
        'tax_minor',i.tax_minor,'total_minor',i.total_minor,'currency',i.currency,'exponent',i.exponent) FROM invoices i WHERE i.id=$2::uuid) AS invoice,
      (SELECT count(*)::int FROM payment_attempts a JOIN invoices i ON i.order_id=a.order_id WHERE i.id=$2::uuid AND a.kind='saved_card') AS saved_attempts,s.auto_renew_enabled AS auto_renew,
      EXISTS (SELECT 1 FROM renewals r WHERE r.invoice_id=$2::uuid AND NOT ${collectsFirstPeriodSql('r.order_id')}) AS charges_invoice,
      m.id AS card_id,m.provider AS card_provider,m.mode AS card_mode,m.brand AS card_brand,m.last_four AS card_last_four,m.exp_month AS card_exp_month,m.exp_year AS card_exp_year
    FROM subscriptions s JOIN customers c ON c.id=s.customer_id
    LEFT JOIN payment_methods m ON m.customer_id=s.customer_id AND m.is_default AND m.status='active' CROSS JOIN billing_settings b WHERE s.id=$1`, [payload.subscription_id, payload.invoice_id ?? null])).rows[0]
  return row && { ...row, outlook: await renewalOutlook(pool, payload.subscription_id, now) }
}

/** Where automatic charges go now, when the caller knows (the payment adapter's provider and mode). Without it a card is judged usable as saved. */
export type CardGateway = { provider: string; mode: string }
const cardUsableAt = (ctx: Context, day: string, target?: CardGateway): boolean =>
  !!ctx.card_id && !!ctx.card_exp_month && !!ctx.card_exp_year && !cardExpired({ exp_month: ctx.card_exp_month, exp_year: ctx.card_exp_year }, new Date(`${day}T00:00:00+03:00`))
  && (!target || (ctx.card_provider === target.provider && ctx.card_mode === target.mode))

/** Why an automatic charge on `day` of `amount` cannot be made, or null when it can. */
function chargeBlock(ctx: Context, day: string, amount: Money | null, target?: CardGateway): SkipReason | null {
  if (!ctx.auto_renew_allowed) return 'plan_not_allowed'
  if (amount && amount.minor < MIN_CHARGE_MINOR) return 'amount_below_minimum'
  return cardUsableAt(ctx, day, target) ? null : 'card_unusable'
}

/**
 * The next automatic try of a declined invoice, worked out from the live rows when the notice is sent: only while automatic renewal is
 * on, a card can still be charged on that day, the decline was not a hard one, and the try comes before dunning would suspend the subscription.
 */
function nextTryOn(payload: Payload, ctx: Context, today: string, target?: CardGateway): string | null {
  if (payload.decline === 'hard' || !ctx.auto_renew || !ctx.invoice_issued_at || ctx.invoice_status !== 'issued') return null
  const planned = chargeDueOn(riyadhDate(ctx.invoice_issued_at), ctx.saved_attempts)
  if (!planned) return null
  const day = planned < today ? today : planned
  if (chargeBlock(ctx, day, null, target)) return null
  // Like dunning: a rejected transfer stops the account whatever the settings say.
  if ((ctx.auto_suspend || ctx.transfer_rejected) && ctx.invoice_stops_at && day >= riyadhDate(ctx.invoice_stops_at)) return null
  return day
}

/** The invoice a notice is about, with its amounts, or null when it names none. */
const noticeInvoice = (ctx: Context): NoticeInvoice | null => {
  const i = ctx.invoice
  if (!i) return null
  const money = (minor: string): Money => ({ minor: Number(minor), currency: i.currency, exponent: i.exponent })
  return { number: i.number, period_start: i.period_start, period_end: i.period_end, subtotal: money(i.subtotal_minor), tax: money(i.tax_minor), total: money(i.total_minor) }
}
/** The default saved card as a notice may name it, or null when there is none. */
const noticeCard = (ctx: Context): NoticeCard | null => ctx.card_id && ctx.card_brand && ctx.card_last_four ? { brand: ctx.card_brand, last_four: ctx.card_last_four } : null
/** The card an automatic renewal on `renewalOn` would charge: automatic renewal on and a default card that is still valid that day. */
const autoRenewCard = (ctx: Context, renewalOn: string | null, target?: CardGateway): NoticeCard | null =>
  ctx.auto_renew && renewalOn && !chargeBlock(ctx, renewalOn, ctx.outlook?.amount ?? null, target) ? noticeCard(ctx) : null

/** Whether the notice is still true now, judged on the live rows rather than on the moment it was queued. */
function stillTrue(payload: Payload, ctx: Context, today: string): boolean {
  switch (payload.type) {
    case 'card_charge_failed': case 'card_charge_skipped': return ['active', 'past_due'].includes(ctx.state) && !ctx.manual_suspension && ctx.invoice_status === 'issued'
    case 'card_expiring': return ctx.state !== 'cancelled' && ctx.auto_renew && ctx.card_id === payload.payment_method_id && daysBetween(today, payload.expires_on!) >= 0
    case 'transfer_rejected': return ctx.invoice_status === 'issued'
    case 'payment_received': return ctx.invoice_status === 'paid'
    // The end of a subscription has its own notice. A return that went back undelivered ended nothing.
    case 'payment_refunded': return ctx.state !== 'cancelled' || ctx.never_opened
    case 'agreement_deferred': return ctx.state !== 'cancelled' && !!ctx.outlook?.waiting
    case 'suspended': return ctx.state === 'suspended' && !ctx.manual_suspension
    case 'overdue': return ctx.state === 'past_due' && !ctx.held && !ctx.manual_suspension && ctx.invoice_status === 'issued'
    case 'suspension_warning': return ctx.state === 'past_due' && !ctx.held && !ctx.manual_suspension && ctx.auto_suspend && !!ctx.grace_ends_at
      && riyadhDate(ctx.grace_ends_at) === payload.grace_ends_on && daysBetween(today, payload.grace_ends_on!) >= 1
    case 'renewal_upcoming': return ctx.state === 'active' && !ctx.manual_suspension && (ctx.outlook?.amount.minor ?? 0) > 0
      && ctx.renewal_on === payload.renewal_on && daysBetween(today, payload.renewal_on!) >= 1
  }
}

/**
 * Queues the scheduled notices, then sends every pending billing notice. Each row is leased so two workers send it once,
 * is re-checked against the live subscription just before sending (a notice that stopped being true is closed, not sent),
 * and a failed send is deferred with a backoff and retried; a customer with no address fails the row loudly.
 */
export async function sendBillingNotices(pool: Pool, input: { now: Date; mail: MailAdapter; returnOrigin?: ReturnOrigin; chargeTarget?: CardGateway; signal?: AbortSignal }): Promise<number> {
  if (input.signal?.aborted) return 0
  await queueScheduledBillingNotices(pool, input.now)
  const rows = (await pool.query(`SELECT id,payload FROM commercial_outbox WHERE kind=$1 AND status='pending' AND next_attempt_at <= now()
    ORDER BY created_at,id LIMIT 50`, [BILLING_NOTICE_KIND])).rows as { id: string; payload: Payload }[]
  const today = riyadhDate(input.now)
  let sent = 0
  for (const row of rows) {
    if (input.signal?.aborted) return sent
    if (!await leaseOutboxRow(pool, row.id)) continue
    try {
      const ctx = await contextOf(pool, row.payload, input.now)
      if (!ctx || !stillTrue(row.payload, ctx, today)) { await completeOutbox(pool, row.id); continue }
      if (!ctx.admin_login) { await failOutbox(pool, row.id, 'no_recipient'); continue }
      const anchor = row.payload.renewal_on ?? row.payload.grace_ends_on ?? row.payload.expires_on
      const notice = billingNotice(row.payload, anchor ? daysBetween(today, anchor) : 0, { autoSuspend: ctx.auto_suspend, origin: await workspaceOrigin(input.returnOrigin, ctx.customer_id), name: ctx.customer_name,
        autoRenewCard: autoRenewCard(ctx, row.payload.renewal_on ?? (row.payload.type === 'transfer_rejected' && ctx.charges_invoice ? today : null), input.chargeTarget), card: noticeCard(ctx), renewalAmount: ctx.outlook?.amount ?? null, agreementWaits: ctx.outlook?.waiting ?? false, aboveLimit: ctx.outlook?.above ?? null,
        invoice: noticeInvoice(ctx), topup: ctx.topup,
        dueOn: ctx.invoice_due_at && riyadhDate(new Date(ctx.invoice_due_at)) >= today ? riyadhDate(new Date(ctx.invoice_due_at)) : null,
        retryOn: row.payload.type === 'card_charge_failed' ? nextTryOn(row.payload, ctx, today, input.chargeTarget) : null,
        autoRenewBlocked: row.payload.type === 'renewal_upcoming' && ctx.auto_renew && row.payload.renewal_on ? chargeBlock(ctx, row.payload.renewal_on, ctx.outlook?.amount ?? null, input.chargeTarget) : null })
      await sendMail(input.mail, { to: ctx.admin_login, message_id: `billing-${row.id}@liwan`, content: notice })
      await completeOutbox(pool, row.id)
      sent++
    } catch (error) { await deferOutbox(pool, row.id, error instanceof Error ? error.message.slice(0, 200) : 'billing_notice_failed') }
  }
  return sent
}
