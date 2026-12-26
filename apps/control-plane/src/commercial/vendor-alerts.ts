import { createHash, randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { TENANT_DELETION_WINDOW_DAYS, type AttentionItem, type AttentionKind } from '@liwan/commercial-contracts'
import { allAttentionItems } from './attention.js'
import { refusalWords, renewalMayStillBill } from './tenant-deletion-notices.js'
import type { MailAdapter } from './mail-adapter.js'
import { sendMail, type MailBlock, type MailContent } from './mail-layout.js'
import type { TelegramSender } from './telegram-adapter.js'
import { WEBHOOK_VERIFICATION_ACTION } from './payment-webhook-verification.js'
import { REJECTION_SUPPRESSED_ACTION } from './form-payments.js'
import { completeOutbox, deferOutbox, failOutbox, leaseOutboxRow, releaseOutbox } from './outbox.js'
import { logText } from '../log-text.js'

export const VENDOR_ALERT_KIND = 'vendor.alert'
/** More alerts than this for one kind of event inside the window collapse into one summary line. */
export const ALERT_BURST_LIMIT = 5
export const ALERT_BURST_WINDOW_HOURS = 1
/** A fact older than this when the scan first sees it (a worker that was down for days, a fresh install) is not announced. */
export const ALERT_LOOKBACK_HOURS = 72
/** The first workspace is late for the owner after this long; the customer is told earlier (workspace-delay-notice.ts). */
export const WORKSPACE_LATE_MINUTES = 30
/** With the outbox backoff (1, 2, 4 ... 60 minutes) this is about eleven hours of retries before a channel gives up. */
export const ALERT_MAX_ATTEMPTS = 12
/** A row that gave up is reopened with a fresh ALERT_MAX_ATTEMPTS budget this long after the give-up, so a channel that comes back still
 * reaches the owner: the interval is the ceiling, not the first failed budget, and the delivered facts are the ones already stored. */
export const ALERT_REOPEN_HOURS = 24
const NAME_MAX = 80
const DETAIL_MAX = 120
const SUBJECT_MAX = 150
const TEXT_MAX = 1200
const DELIVERY_BATCH = 50

type Env = Record<string, string | undefined>
type Money = { minor: number; currency: string; exponent: number }
type Need = 'none' | 'maybe' | 'yes'

const EVENTS = {
  workspace_late: { title: 'مساحة العميل لم تُسلَّم بعد 30 دقيقة', plural: 'مساحات متأخرة', need: 'maybe', collapsible: false, todo: 'إن لم تُسلَّم خلال دقائق فافتح صفحة العميل وراجع حالة التجهيز.' },
  bank_transfer_claimed: { title: 'عميل أبلغ عن تحويل بنكي بانتظار تأكيدك', plural: 'تحويلات بانتظار التأكيد', need: 'yes', collapsible: false, todo: 'تحقق من وصول المبلغ إلى حسابك ثم أكّد التحويل من صفحة العميل.' },
  payment_received: { title: 'دفعة مستلمة', plural: 'دفعات مستلمة', need: 'none', collapsible: true, todo: 'لا إجراء مطلوب.' },
  payment_overdue: { title: 'فاتورة اشتراك لم تُسدَّد', plural: 'فواتير لم تُسدَّد', need: 'none', collapsible: true, todo: 'لا إجراء الآن، أُبلغ العميل.' },
  subscription_suspended: { title: 'عُلِّق اشتراك لعدم السداد', plural: 'اشتراكات عُلِّقت لعدم السداد', need: 'none', collapsible: true, todo: 'لا إجراء مطلوب.' },
  cancel_requested: { title: 'عميل ألغى تجديد اشتراكه', plural: 'إلغاءات تجديد', need: 'none', collapsible: true, todo: 'لا إجراء مطلوب.' },
  cancel_withdrawn: { title: 'عميل تراجع عن إلغاء اشتراكه', plural: 'تراجعات عن الإلغاء', need: 'none', collapsible: true, todo: 'لا إجراء مطلوب.' },
  refund_requested: { title: 'طُلب استرداد لعميل', plural: 'طلبات استرداد', need: 'none', collapsible: true, todo: 'لا إجراء مطلوب.' },
  refund_completed: { title: 'اكتمل استرداد لعميل', plural: 'استردادات مكتملة', need: 'none', collapsible: true, todo: 'لا إجراء مطلوب.' },
  refund_rejected: { title: 'فشل استرداد لعميل', plural: 'استردادات فاشلة', need: 'yes', collapsible: false, todo: 'افتح صفحة العميل وراجع السبب قبل أي محاولة ثانية.' },
  refund_not_sent: { title: 'استرداد لعميل لم يُرسل إلى مزود الدفع', plural: 'استردادات لم تُرسل', need: 'yes', collapsible: false, todo: 'لم يخرج المبلغ من مزود الدفع. افتح صفحة العميل وراجع السبب، ثم ردّ المبلغ يدويًا إن لزم.' },
  refund_unrecorded: { title: 'استرداد عالق دون تسجيل', plural: 'استردادات عالقة', need: 'yes', collapsible: false, todo: 'قد يكون المبلغ ردّ للعميل فلا تُعد الاسترداد. راجع سبب تعذّر التسجيل.' },
  trial_converted: { title: 'انتهت تجربة وتحوّلت إلى اشتراك مدفوع', plural: 'تجارب تحوّلت إلى مدفوعة', need: 'none', collapsible: true, todo: 'لا إجراء مطلوب.' },
  trial_free_base: { title: 'انتهت تجربة ورجع العميل إلى الباقة المجانية', plural: 'تجارب رجعت إلى الباقة المجانية', need: 'none', collapsible: true, todo: 'لا إجراء مطلوب.' },
  deletion_requested: { title: 'عميل طلب حذف مساحته وينتظر رمز التأكيد', plural: 'طلبات حذف مساحة', need: 'maybe', collapsible: false, todo: 'إن لم يكن الطلب مشروعًا فاسحبه من صفحة العميل.' },
  deletion_confirmed: { title: 'عميل أكّد حذف مساحته', plural: 'تأكيدات حذف مساحة', need: 'maybe', collapsible: false, todo: `بدأت مهلة ${TENANT_DELETION_WINDOW_DAYS} يومًا ولم يُحذف شيء. إن لم يكن الطلب مشروعًا فاسحبه من صفحة العميل.` },
  deletion_withdrawn: { title: 'سُحب طلب حذف مساحة عميل', plural: 'طلبات حذف مسحوبة', need: 'none', collapsible: false, todo: 'لا إجراء مطلوب.' },
  deletion_due: { title: 'بدأت المهلة الأخيرة لحذف مساحة عميل', plural: 'مهل حذف أخيرة', need: 'maybe', collapsible: false, todo: 'المساحة ما زالت تعمل ويمكن سحب الطلب. إن لم يكن الطلب مشروعًا فاسحبه من صفحة العميل قبل نهاية المهلة، وإلا ينفّذ النظام الحذف تلقائيًا.' },
  deletion_stuck: { title: 'تعثّر حذف مساحة عميل', plural: 'حذف مساحات متعثر', need: 'yes', collapsible: false, todo: 'افتح صفحة العميل وراجع الخطوة التي تعثرت وسببها. لا يُنفَّذ شيء غير قابل للتراجع قبل أن تنجح الخطوات السابقة.' },
  webhook_verification: { title: 'مزود الدفع أرسل رمز تسجيل الـwebhook', plural: 'رموز تسجيل webhook', need: 'yes', collapsible: false, todo: 'أدخل الرمز في لوحة مزود الدفع خلال 30 دقيقة. بعد خمس محاولات خاطئة يُقفل التسجيل.' },
  form_rejection_suppressed: { title: 'سجل رفض دفعات البطاقة توقف لطلب واحد', plural: 'طلبات توقف سجل رفض دفعاتها', need: 'yes', collapsible: false, todo: 'تجاوز طلب واحد حدّ السجل في الساعة فلم تُكتب بقية الرفضات له. افتح صفحة العميل وراجع دفعاته عند مزود الدفع، فقد يكون أحدهم يرسل دفعات بالمفتاح العام.' },
  liwan_event_rejected: { title: 'حدث من ليوان رُفض ولم يُطبَّق', plural: 'أحداث من ليوان رُفضت', need: 'yes', collapsible: true, todo: 'راجع سبب الرفض المذكور وأصلح سببه في ليوان أو هنا. بعدها يعالج النظام الحدث من جديد عند إعادة إرساله من ليوان.' },
  billing_source_issue: { title: 'مشكلة في اشتراك قادم من ليوان تحتاج مراجعة', plural: 'مشكلات في اشتراكات ليوان', need: 'yes', collapsible: true, todo: 'افتح قائمة المشكلات المفتوحة لمصدر الفوترة وأصلح سبب المشكلة. تُغلق المشكلة وحدها عند زوال سببها، إلا الأنواع revision_conflict وended_reopen_refused وinvoice_conflict وfounding_skipped فتبقى مفتوحة بعد مراجعتها.' },
  workspace_maintenance_open: { title: 'مساحة عميل ما زالت مغلقة للصيانة', plural: 'مساحات مغلقة للصيانة', need: 'yes', collapsible: false, todo: 'أكمل التبديل أو افتح المساحة بالأمر workspace-maintenance مع الخيار --off. ما دامت مغلقة لا يدخلها أحد، والطلبات المدفوعة تنتظر دون استرداد.' },
  attention: { title: 'يحتاج انتباهك', plural: 'بنود تحتاج انتباهك', need: 'yes', collapsible: true, todo: 'افتح قائمة الانتباه في لوحة التحكم.' },
} as const satisfies Record<string, { title: string; plural: string; need: Need; collapsible: boolean; todo: string }>
export type AlertEvent = keyof typeof EVENTS

/**
 * Attention kinds with no alert of their own here: `past_due` is the overdue-invoice alert, `renewal_soon` needs nothing from the owner,
 * `service_down` is alerted only by the host timer (deploy/control-plane/service_health_alert.py), which still works when the mail adapter
 * or the worker is down, and `alert_failed` is an alert the channels could not carry, so it waits in the attention list instead.
 */
const ATTENTION_ALERT_EVENT: Partial<Record<AttentionKind, AlertEvent>> = { bank_transfer_claimed: 'bank_transfer_claimed', refund_rejected: 'refund_rejected', refund_not_sent: 'refund_not_sent', refund_unrecorded: 'refund_unrecorded', tenant_deletion_due: 'deletion_due', tenant_deletion_stuck: 'deletion_stuck' }
const ATTENTION_SKIPPED: readonly AttentionKind[] = ['past_due', 'renewal_soon', 'service_down', 'alert_failed']
const ATTENTION_LABELS: Record<Exclude<AttentionKind, 'bank_transfer_claimed' | 'refund_rejected' | 'refund_not_sent' | 'refund_unrecorded' | 'tenant_deletion_due' | 'tenant_deletion_stuck' | 'past_due' | 'renewal_soon' | 'service_down' | 'alert_failed'>, string> = {
  transfer_review_pending: 'تحويل سجّلته المبيعات ينتظر مراجعة المالية',
  billing_blocked: 'الفوترة موقوفة لهذا العميل',
  free_base_blocked: 'تعذّر رجوع العميل إلى الباقة المجانية',
  renewal_failed: 'فشل تجديد الاشتراك',
  trial_end_overdue: 'تجربة انتهت ولم تُغلق',
  suspension_undelivered: 'التعليق لم يصل إلى مساحة العميل',
  resume_undelivered: 'استئناف الاشتراك لم يصل إلى مساحة العميل',
  stalled_activation: 'تفعيل الاشتراك متعثر',
  onboarding_needs_intervention: 'تأهيل مساحة عميل موقوف يحتاج مراجعة',
  invitation_failed: 'تعذّر إرسال دعوة المدير',
  notice_failed: 'تعذّر إرسال إشعار للعميل',
  operation_failed: 'عملية تشغيل فاشلة',
  shared_operation_failed: 'عملية على البيئة المشتركة تحتاج مراجعة',
  setup_required: 'الإعداد التجاري لم يكتمل',
  renewal_missed: 'تجديد فات موعده',
  form_payment_review: 'دفعة بطاقة تحتاج مراجعة عند المزود',
}

const UNSAFE_TEXT = /[\u0000-\u001f\u007f-\u009f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g

/** Text from a customer or a provider is data: control and bidi characters go, whitespace collapses, the length is capped. */
export function cleanAlertText(value: unknown, max: number): string {
  const text = String(value ?? '').replace(UNSAFE_TEXT, ' ').replace(/\s+/g, ' ').trim()
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

const formatMoney = (m: Money) => `${(m.minor / 10 ** m.exponent).toFixed(m.exponent)} ${cleanAlertText(m.currency, 3)}`

type Candidate = { key: string; event: AlertEvent; customerId: string | null; name: string; lines: string[]; title?: string; amount?: Money; /** An alert about no customer (the payment provider): the message does not name one. */ noCustomer?: true }

const NEED_TAG: Record<Need, string> = { none: '[للعلم]', maybe: '[قد يتطلب إجراء]', yes: '[يتطلب إجراء]' }

const consoleLink = (origin: string | undefined, customerId: string | null) => origin ? `${origin.replace(/\/+$/, '')}${customerId ? `/customers/${customerId}` : '/customers'}` : null

/** What an alert is made of; the subject, the Telegram text and the email are all derived from these parts at delivery. */
type AlertParts = { title: string; lines: string[]; todo: string; link: string | null }
type StoredAlert = { event?: AlertEvent; title?: string; lines?: string[]; todo?: string; link?: string | null
  /** An alert queued before the parts were stored carries only its subject and Telegram text. */
  subject?: string; text?: string; sent_email?: boolean; sent_telegram?: boolean }

const alertSubject = (event: AlertEvent, title: string) => cleanAlertText(`${NEED_TAG[EVENTS[event].need]} ${title}`, SUBJECT_MAX)
const alertText = (subject: string, p: AlertParts) => [subject, ...p.lines, p.todo, ...(p.link ? [`الرابط: ${p.link}`] : [])].join('\n').slice(0, TEXT_MAX)

/** The owner's alert mail: Arabic only (the operator's own language; the lines carry customer and provider text as data). */
export function alertContent(subject: string, p: AlertParts): MailContent {
  return { title: { ar: p.title }, tag: { ar: 'تنبيه للمالك', en: 'Owner alert' }, subject,
    blocks: [...p.lines.map((line): MailBlock => ({ type: 'p', ar: line })), ...(p.todo ? [{ type: 'note', ar: p.todo } as const] : []),
      ...(p.link ? [{ type: 'button', ar: 'فتح لوحة التحكم', en: 'Open the console', url: p.link } as const] : [])] }
}

/** The subject, Telegram text and email of a stored alert; a legacy row (subject and text only) is rendered from those two. */
function messagesOf(alert: StoredAlert): { subject: string; text: string; content: MailContent } {
  if (alert.title !== undefined && alert.event && EVENTS[alert.event]) {
    const parts: AlertParts = { title: alert.title, lines: alert.lines ?? [], todo: alert.todo ?? '', link: alert.link ?? null }
    const subject = alertSubject(alert.event, parts.title)
    return { subject, text: alertText(subject, parts), content: alertContent(subject, parts) }
  }
  const subject = cleanAlertText(alert.subject, SUBJECT_MAX)
  const text = String(alert.text ?? '').slice(0, TEXT_MAX)
  const lines = text.split('\n')
  return { subject, text, content: alertContent(subject, { title: subject, lines: lines[0] === subject ? lines.slice(1) : lines, todo: '', link: null }) }
}

function messageOf(c: Candidate, origin: string | undefined): AlertParts {
  const spec = EVENTS[c.event]
  const lines = [...(c.noCustomer ? [] : [`العميل: ${cleanAlertText(c.name, NAME_MAX) || 'غير مسمّى'}`]), ...(c.amount ? [`المبلغ: ${formatMoney(c.amount)}`] : []), ...c.lines]
  return { title: c.title ?? spec.title, lines, todo: spec.todo, link: consoleLink(origin, c.customerId) }
}

function summaryOf(event: AlertEvent, count: number, origin: string | undefined): AlertParts {
  const spec = EVENTS[event]
  return { title: `${spec.plural}: ${count}`, lines: [`وقع ${count} من هذا النوع في وقت قصير فجُمعت في رسالة واحدة.`], todo: spec.todo, link: consoleLink(origin, null) }
}

const money = (row: { total_minor?: unknown; currency?: unknown; exponent?: unknown }): Money | undefined =>
  row.total_minor != null && row.currency ? { minor: Number(row.total_minor), currency: String(row.currency), exponent: Number(row.exponent) } : undefined

const attentionKey = (i: AttentionItem) => ['attention', i.kind, i.customer_id ?? i.tenant_id ?? i.operation_id ?? i.name, i.operation_id ?? '', i.invoice_id ?? '', i.since].join(':')

/** The attention list is the source for what only the owner can fix; an item alerts when it first appears and not again while it stays (`since` is part of the key). */
async function attentionCandidates(pool: Pool): Promise<Candidate[]> {
  const items = (await allAttentionItems(pool)).filter(i => !ATTENTION_SKIPPED.includes(i.kind))
  const invoiceIds = [...new Set(items.map(i => i.invoice_id).filter((id): id is string => !!id))]
  const invoices = new Map<string, Record<string, unknown>>()
  if (invoiceIds.length) for (const row of (await pool.query(`SELECT i.id,i.total_minor,i.currency,i.exponent,k.sender_reference FROM invoices i
    LEFT JOIN bank_transfer_claims k ON k.invoice_id=i.id WHERE i.id=ANY($1::uuid[])`, [invoiceIds])).rows) invoices.set(row.id, row)
  return items.map((item): Candidate => {
    const invoice = item.invoice_id ? invoices.get(item.invoice_id) : undefined
    const event = ATTENTION_ALERT_EVENT[item.kind] ?? 'attention'
    const detail = cleanAlertText(item.detail, DETAIL_MAX)
    const lines: string[] = []
    if (item.kind === 'bank_transfer_claimed') {
      if (detail) lines.push(`تاريخ التحويل المذكور: ${detail}`)
      const reference = cleanAlertText(invoice?.sender_reference, DETAIL_MAX)
      if (reference) lines.push(`مرجع المرسل المذكور: ${reference}`)
    } else if (detail) lines.push(`السبب: ${detail}`)
    const label = event === 'attention' ? ATTENTION_LABELS[item.kind as keyof typeof ATTENTION_LABELS] : undefined
    return { key: attentionKey(item), event, customerId: item.customer_id, name: item.name, lines, amount: invoice ? money(invoice) : undefined,
      ...(label ? { title: `${EVENTS.attention.title}: ${label}` } : {}) }
  })
}

/** Facts that already sit in a durable row: a billing notice queued with the state change, an audit event, a credit note, a trial outcome. */
async function factCandidates(pool: Pool, since: Date, now: Date): Promise<Candidate[]> {
  const out: Candidate[] = []
  const add = (key: string, event: AlertEvent, row: { customer_id: string; name: string }, extra: Partial<Candidate> = {}) =>
    out.push({ key, event, customerId: row.customer_id, name: row.name, lines: [], ...extra })

  for (const row of (await pool.query(`SELECT c.id AS customer_id,c.name FROM orders o JOIN subscriptions s ON s.id=o.subscription_id JOIN customers c ON c.id=o.customer_id
    WHERE o.kind='new' AND o.payment_state='not_required' AND NOT o.cancelled AND s.applied_revision_id IS NULL
      AND o.created_at >= $1 AND o.created_at <= $2::timestamptz - make_interval(mins => $3::int)`, [since, now, WORKSPACE_LATE_MINUTES])).rows)
    add(`workspace-late:${row.customer_id}`, 'workspace_late', row, { lines: ['لم تُسلَّم مساحة العمل الأولى بعد.'] })

  // The billing notice is queued in the transaction that changes the state, so its row is the one durable record of these three facts.
  const noticeEvent = { payment_received: 'payment_received', overdue: 'payment_overdue', suspended: 'subscription_suspended' } as const
  for (const row of (await pool.query(`SELECT ob.id,ob.payload->>'type' AS type,ob.payload->'amount' AS amount,c.id AS customer_id,c.name,i.total_minor,i.currency,i.exponent
    FROM commercial_outbox ob JOIN subscriptions s ON s.id::text=ob.aggregate_id JOIN customers c ON c.id=s.customer_id
    LEFT JOIN invoices i ON i.id::text=ob.payload->>'invoice_id'
    WHERE ob.kind='billing.notice' AND ob.payload->>'type' IN ('payment_received','overdue','suspended') AND ob.created_at >= $1`, [since])).rows)
    add(`notice:${row.id}`, noticeEvent[row.type as keyof typeof noticeEvent], row, { amount: row.amount ?? money(row) })

  for (const row of (await pool.query(`SELECT a.id,a.action,a.metadata->>'effective_on' AS effective_on,c.id AS customer_id,c.name FROM audit_events a
    JOIN subscriptions s ON s.id::text=a.subject JOIN customers c ON c.id=s.customer_id
    WHERE a.action IN ('subscription.cancel_requested','subscription.cancel_withdrawn') AND a.created_at >= $1`, [since])).rows) {
    const cancelled = row.action === 'subscription.cancel_requested'
    add(`audit:${row.id}`, cancelled ? 'cancel_requested' : 'cancel_withdrawn', row,
      { lines: cancelled && row.effective_on ? [`ينتهي الاشتراك في ${cleanAlertText(row.effective_on, 10)} ويرجع إلى الباقة المجانية.`] : [] })
  }

  // A deletion request's three customer steps are audit events written in the transaction that changes the state; the due step is the attention item.
  const deletionEvent = { 'tenant_deletion.requested': 'deletion_requested', 'tenant_deletion.confirmed': 'deletion_confirmed', 'tenant_deletion.withdrawn': 'deletion_withdrawn' } as const
  for (const row of (await pool.query(`SELECT a.id,a.action,a.metadata->>'due_at' AS due_at,a.metadata->>'by' AS by,a.metadata->>'renewal_outcome' AS renewal_outcome,a.metadata->>'renewal_refusal' AS renewal_refusal,
      c.id AS customer_id,c.name FROM audit_events a JOIN customers c ON c.id::text=a.subject
    WHERE a.action IN ('tenant_deletion.requested','tenant_deletion.confirmed','tenant_deletion.withdrawn') AND a.created_at >= $1`, [since])).rows) {
    const lines: string[] = []
    if (row.action === 'tenant_deletion.confirmed') {
      if (row.due_at) lines.push(`الحذف مجدول في ${cleanAlertText(row.due_at, 10)} ما لم يُسحب الطلب، ولم يُحذف شيء بعد.`)
      if (renewalMayStillBill(row.renewal_outcome, row.renewal_refusal)) lines.push(`لم يُوقف تجديد الاشتراك لأن ${refusalWords(row.renewal_refusal, 'ar')}. لن تُفتح فترة مدفوعة جديدة لكن ما أُصدر من فواتير يبقى مستحقًا.`)
    } else if (row.action === 'tenant_deletion.withdrawn' && row.by) lines.push(`سحبه: ${row.by === 'vendor' ? 'فريقنا نيابة عن العميل' : 'العميل'}.`)
    else if (row.action === 'tenant_deletion.requested') lines.push('أُرسل رمز التأكيد إلى بريد المدير المسجل.')
    add(`audit:${row.id}`, deletionEvent[row.action as keyof typeof deletionEvent], row, { lines })
  }

  // The provider's webhook registration code: an audit event written when the event arrives, so a worker that was down still announces it.
  for (const row of (await pool.query(`SELECT a.id,a.metadata->>'webhook_id' AS webhook_id,a.metadata->>'code' AS code,a.metadata->>'authenticated' AS authenticated FROM audit_events a
    WHERE a.action='${WEBHOOK_VERIFICATION_ACTION}' AND a.created_at >= $1`, [since])).rows)
    out.push({ key: `audit:${row.id}`, event: 'webhook_verification', customerId: null, name: 'payment provider', noCustomer: true,
      lines: [`معرّف الـwebhook: ${cleanAlertText(row.webhook_id, 64)}`, `الرمز: ${cleanAlertText(row.code, 6)}`,
        'أدخل الرمز فقط إذا كان معرّف الـwebhook أعلاه هو المعروض لـwebhook الذي سجّلته في لوحة مزود الدفع.',
        ...(row.authenticated === 'true' ? [] : ['الحدث وصل بلا الرمز السري المشترك فلم يُتحقق من مصدره، وهو مقبول لأنك فتحت التسجيل.'])] })

  // The card form's rejection budget of one order was spent: one audit row per order per hour says so, so the log's gap is never silent.
  for (const row of (await pool.query(`SELECT a.id,a.subject,a.metadata->>'last_reason' AS last_reason FROM audit_events a
    WHERE a.action='${REJECTION_SUPPRESSED_ACTION}' AND a.created_at >= $1`, [since])).rows)
    out.push({ key: `audit:${row.id}`, event: 'form_rejection_suppressed', customerId: null, name: 'payment provider', noCustomer: true,
      lines: [`الطلب: ${cleanAlertText(row.subject, 40)}`, `آخر سبب لم يُكتب: ${cleanAlertText(row.last_reason, 40)}`] })

  // A signed event from the Liwan instance that the receiver refused (src/events): its id, type and reason only, never its body.
  for (const row of (await pool.query(`SELECT id::text AS id,type,reason,(extract(epoch FROM updated_at)*1000)::bigint AS at FROM received_events
    WHERE status='rejected' AND updated_at >= $1`, [since])).rows)
    out.push({ key: `liwan-event:${row.id}:${row.at}`, event: 'liwan_event_rejected', customerId: null, name: 'Liwan', noCustomer: true,
      lines: [`معرّف الحدث: ${row.id}`, `النوع: ${cleanAlertText(row.type, 80)}`, `سبب الرفض: ${cleanAlertText(row.reason, 40)}`] })

  // An issue of the billing source (src/billing-source): the kind and the subject name the fact, the detail holds codes and counts only.
  for (const row of (await pool.query(`SELECT id::text AS id,kind,subject,detail FROM billing_source_issues WHERE opened_at >= $1`, [since])).rows)
    out.push({ key: `billing-source-issue:${row.id}`, event: 'billing_source_issue', customerId: null, name: 'Liwan', noCustomer: true,
      lines: [`النوع: ${cleanAlertText(row.kind, 40)}`, `الموضوع: ${cleanAlertText(row.subject, 80)}`,
        ...Object.entries(row.detail as Record<string, unknown>).map(([k, v]) => `${cleanAlertText(k, 40)}: ${cleanAlertText(v, 80)}`)] })

  const notes = `SELECT n.id,n.amount_minor AS total_minor,n.currency,n.exponent,c.id AS customer_id,c.name FROM invoice_adjustments n JOIN customers c ON c.id=n.customer_id
    WHERE n.origin='vendor' AND n.cause='vendor_refund'`
  for (const row of (await pool.query(`${notes} AND n.created_at >= $1`, [since])).rows) add(`refund-requested:${row.id}`, 'refund_requested', row, { amount: money(row) })
  for (const row of (await pool.query(`${notes} AND n.status='refunded' AND n.refunded_at >= $1`, [since])).rows) add(`refund-completed:${row.id}`, 'refund_completed', row, { amount: money(row) })

  for (const row of (await pool.query(`SELECT s.id,s.trial_outcome,s.trial_ended_at,c.id AS customer_id,c.name FROM subscriptions s JOIN customers c ON c.id=s.customer_id
    WHERE s.trial_outcome IS NOT NULL AND s.trial_ended_at >= $1`, [since])).rows) {
    const free = row.trial_outcome === 'free_base'
    add(`trial-end:${row.id}:${new Date(row.trial_ended_at).getTime()}`, free ? 'trial_free_base' : 'trial_converted', row,
      { lines: row.trial_outcome === 'kept_subset' ? ['أبقى جزءًا من الباقة ورجع الباقي إلى الباقة المجانية.'] : [] })
  }

  // A workspace left closed for maintenance: told after an hour, then once for each further day. It has no lookback, because it lasts until someone opens it.
  for (const row of (await pool.query(`SELECT m.id,m.operator,m.reason,floor(extract(epoch FROM $1::timestamptz-m.opened_at)/3600)::int AS hours,c.id AS customer_id,COALESCE(c.name,t.name) AS name,
      (SELECT count(*)::int FROM orders o JOIN subscriptions s ON s.id=o.subscription_id WHERE s.tenant_id=t.id AND o.payment_state='paid' AND NOT o.cancelled AND o.fulfillment_state<>'applied') AS paid_waiting
    FROM workspace_maintenance m JOIN tenants t ON t.id=m.control_tenant_id LEFT JOIN customers c ON c.tenant_id=t.id
    WHERE m.closed_at IS NULL AND m.opened_at <= $1::timestamptz - interval '1 hour'`, [now])).rows)
    out.push({ key: `workspace-maintenance:${row.id}:${Math.floor(row.hours / 24)}`, event: 'workspace_maintenance_open', customerId: row.customer_id, name: row.name,
      lines: [`مغلقة منذ ${row.hours} ساعة.`, `أغلقها: ${cleanAlertText(row.operator, 80)}`, `السبب: ${cleanAlertText(row.reason, DETAIL_MAX)}`,
        ...(row.paid_waiting ? [`طلبات مدفوعة تنتظر التسليم: ${row.paid_waiting}`] : [])] })
  return out
}

/** Which channels can deliver now, and why the others cannot. The off switch is `off`, `0`, `false` or `no`. */
export function alertChannels(env: Env, deps: { mail?: MailAdapter; telegram?: TelegramSender }) {
  const off = (v: string | undefined) => /^(off|0|false|no)$/i.test((v ?? '').trim())
  const to = (env.LIWAN_VENDOR_ALERT_EMAIL_TO ?? '').trim()
  const notes: string[] = []
  let email: { to: string; mail: MailAdapter } | null = null
  if (off(env.LIWAN_VENDOR_ALERT_EMAIL)) notes.push('email switched off')
  else if (!to) notes.push('email has no recipient (LIWAN_VENDOR_ALERT_EMAIL_TO)')
  else if (!/^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$/.test(to)) notes.push('email recipient is not a single address')
  else if (!deps.mail) notes.push('email has no mail adapter')
  else email = { to, mail: deps.mail }
  let telegram: TelegramSender | null = null
  if (off(env.LIWAN_VENDOR_ALERT_TELEGRAM)) notes.push('telegram switched off')
  else if (!deps.telegram) notes.push('telegram is not configured')
  else telegram = deps.telegram
  return { email, telegram, notes }
}

type Row = { key: string; aggregate: string; payload: Record<string, unknown>; done?: boolean }

async function insertRows(pool: Pool, rows: Row[]) {
  for (const row of rows) await pool.query(`INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status,processed_at) VALUES($1,$2,$3,$4,$5::jsonb,$6,CASE WHEN $6='done' THEN now() END)
    ON CONFLICT DO NOTHING`, [randomUUID(), VENDOR_ALERT_KIND, row.aggregate, row.key, JSON.stringify(row.payload), row.done ? 'done' : 'pending'])
}

/**
 * Queues one alert per new fact. A burst collapses: when an event kind already has ALERT_BURST_LIMIT alerts in the last
 * ALERT_BURST_WINDOW_HOURS hours, further facts of that kind are recorded as held (never alerted twice) and announced by one
 * summary line, at most one per kind per window. Kinds that need the owner (a bank transfer, a failed refund) never collapse.
 */
async function queueAlerts(pool: Pool, found: Candidate[], origin: string | undefined) {
  const unique = [...new Map(found.map(c => [c.key, c])).values()]
  const known = new Set((await pool.query('SELECT dedupe_key FROM commercial_outbox WHERE kind=$1 AND dedupe_key=ANY($2::text[])', [VENDOR_ALERT_KIND, unique.map(c => c.key)])).rows.map(r => r.dedupe_key))
  const fresh = unique.filter(c => !known.has(c.key))
  const window = `now() - make_interval(hours => ${ALERT_BURST_WINDOW_HOURS})`
  const recent = new Map((await pool.query(`SELECT payload->>'event' AS event,count(*) FILTER (WHERE payload->>'summary' IS NULL)::int AS alerts,
      count(*) FILTER (WHERE payload->>'summary'='true')::int AS summaries FROM commercial_outbox WHERE kind=$1 AND created_at >= ${window} GROUP BY 1`, [VENDOR_ALERT_KIND]))
    .rows.map(r => [r.event as string, r as { alerts: number; summaries: number }]))
  const held = (await pool.query(`SELECT id,payload->>'event' AS event FROM commercial_outbox WHERE kind=$1 AND payload->>'held'='true'`, [VENDOR_ALERT_KIND])).rows as { id: string; event: AlertEvent }[]
  const events = new Set<AlertEvent>([...fresh.map(c => c.event), ...held.map(h => h.event)])
  const rows: Row[] = []
  for (const event of events) {
    const spec = EVENTS[event]
    const mine = fresh.filter(c => c.event === event)
    const heldBefore = held.filter(h => h.event === event)
    const state = recent.get(event) ?? { alerts: 0, summaries: 0 }
    const over = spec.collapsible && mine.length > 0 && state.alerts + mine.length > ALERT_BURST_LIMIT
    const individual = over ? [] : mine
    const collapsed = over ? mine : []
    for (const c of individual) rows.push({ key: c.key, aggregate: c.customerId ?? 'vendor', payload: { event, customer_id: c.customerId, ...messageOf(c, origin) } })
    const summaryDue = spec.collapsible && state.summaries === 0 && collapsed.length + heldBefore.length > 0
    if (summaryDue) {
      const count = collapsed.length + heldBefore.length
      const digest = createHash('sha256').update([...collapsed.map(c => c.key), ...heldBefore.map(h => h.id)].sort().join('|')).digest('hex').slice(0, 24)
      rows.push({ key: `summary:${event}:${digest}`, aggregate: 'vendor', payload: { event, summary: true, count, ...summaryOf(event, count, origin) } })
      if (heldBefore.length) await pool.query(`UPDATE commercial_outbox SET payload=(payload-'held')||'{"summarized":true}'::jsonb WHERE id=ANY($1::uuid[])`, [heldBefore.map(h => h.id)])
    }
    for (const c of collapsed) rows.push({ key: c.key, aggregate: c.customerId ?? 'vendor', done: true,
      payload: { event, customer_id: c.customerId, ...(summaryDue ? { summarized: true } : { held: true }), ...messageOf(c, origin) } })
  }
  await insertRows(pool, rows)
  return rows.filter(r => !r.done).length
}

type Pending = { id: string; attempts: number; payload: StoredAlert }

async function markSent(pool: Pool, id: string, channel: 'email' | 'telegram') {
  await pool.query(`UPDATE commercial_outbox SET payload=payload||jsonb_build_object($2::text,true) WHERE id=$1`, [id, `sent_${channel}`])
}

const reason = (error: unknown) => cleanAlertText(error instanceof Error ? (error as { code?: string }).code ?? error.message : 'error', 120)

/**
 * Reopens the rows that gave up, the way the sibling notifiers reopen their own failed rows (workspace-delay-notice.ts, trial-notices.ts),
 * with the difference the interval makes: a channel outage is not a customer fact, so the row waits ALERT_REOPEN_HOURS and then gets a fresh
 * attempt budget. The channels that already took the message keep their `sent_` flag, so the fact is never announced twice.
 */
async function reopenGivenUp(pool: Pick<Pool, 'query'>): Promise<void> {
  await pool.query(`UPDATE commercial_outbox SET status='pending', processed_at=NULL, attempts=0, next_attempt_at=now(), payload=payload-'error'
    WHERE kind=$1 AND status='failed' AND COALESCE(processed_at, created_at) <= now() - make_interval(hours => ${ALERT_REOPEN_HOURS})`, [VENDOR_ALERT_KIND])
}

/** Each configured channel is tried on its own; a channel that already took the message is never sent it again, and one failing never stops the other. */
async function deliver(pool: Pool, input: { env: Env; mail?: MailAdapter; telegram?: TelegramSender; signal?: AbortSignal; log: (m: string, e?: unknown) => void }) {
  const channels = alertChannels(input.env, input)
  // A row that gave up is retried once ALERT_REOPEN_HOURS have passed. Only while a channel is configured: without one the reopened row
  // would be completed as skipped and its fact lost, while a failed row stays in the attention list until it is delivered.
  if (channels.email || channels.telegram) await reopenGivenUp(pool)
  const rows = (await pool.query(`SELECT id,attempts,payload FROM commercial_outbox WHERE kind=$1 AND status='pending' AND next_attempt_at <= now() ORDER BY created_at,id LIMIT ${DELIVERY_BATCH}`, [VENDOR_ALERT_KIND])).rows as Pending[]
  let sent = 0
  for (const row of rows) {
    if (input.signal?.aborted) return sent
    const lease = await leaseOutboxRow(pool, row.id)
    if (!lease) continue
    if (!channels.email && !channels.telegram) {
      await pool.query(`UPDATE commercial_outbox SET payload=payload||'{"skipped":"no_channel_configured"}'::jsonb WHERE id=$1`, [row.id])
      await completeOutbox(pool, row.id)
      try { input.log(`vendor alert ${row.id} completed without sending: no alert channel is configured (${channels.notes.join('; ')})`) } catch { /* never throw */ }
      continue
    }
    if (input.signal?.aborted) { await releaseOutbox(pool, row.id, lease); return sent }
    const failures: string[] = []
    const { text, content } = messagesOf(row.payload)
    if (channels.email && !row.payload.sent_email) {
      try { await sendMail(channels.email.mail, { to: channels.email.to, message_id: `vendor-alert-${row.id}@liwan`, content }); await markSent(pool, row.id, 'email') }
      catch (error) { failures.push(`email: ${reason(error)}`) }
    }
    if (channels.telegram && !row.payload.sent_telegram) {
      try { await channels.telegram.send(text); await markSent(pool, row.id, 'telegram') }
      catch (error) { failures.push(`telegram: ${reason(error)}`) }
    }
    if (!failures.length) { await completeOutbox(pool, row.id); sent++; continue }
    const message = failures.join('; ')
    if (row.attempts + 1 >= ALERT_MAX_ATTEMPTS) { await failOutbox(pool, row.id, message); try { input.log(`vendor alert ${row.id} gave up: ${message}`) } catch { /* never throw */ } }
    else await deferOutbox(pool, row.id, message)
  }
  return sent
}

export type VendorAlertInput = {
  now: Date; env: Env; mail?: MailAdapter; telegram?: TelegramSender
  /** The vendor console origin (ADMIN_ORIGIN); without it the messages carry no link. */
  consoleOrigin?: string
  signal?: AbortSignal; log?: (message: string, error?: unknown) => void
}

/**
 * Scans the durable facts for what the owner should hear about, queues one alert per fact (the key names the fact, so a
 * re-run or a restart never queues it twice) and delivers every due alert by email and Telegram. Returns the number delivered.
 */
export async function sendVendorAlerts(pool: Pool, input: VendorAlertInput): Promise<number> {
  const log = input.log ?? ((m: string, e?: unknown) => console.error('[vendor-alerts] %s %s', logText(m), logText(e ?? '')))
  if (input.signal?.aborted) return 0
  const since = new Date(input.now.getTime() - ALERT_LOOKBACK_HOURS * 3_600_000)
  try {
    const found = [...await factCandidates(pool, since, input.now), ...await attentionCandidates(pool)]
    await queueAlerts(pool, found, input.consoleOrigin)
  } catch (error) { try { log('vendor alert scan failed; pending alerts are still delivered', error) } catch { /* never throw */ } }
  return deliver(pool, { env: input.env, mail: input.mail, telegram: input.telegram, signal: input.signal, log })
}
