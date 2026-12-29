import type { PoolClient } from 'pg'
import { enqueueOutbox } from '../commercial/outbox.js'
import { VENDOR_ALERT_KIND } from '../commercial/vendor-alerts.js'

const CAUSES = {
  crm_refused: { title: 'مساحة ليوان ترفض طلبات التجربة', todo: 'راجع مفتاحي التجربة ومدخلي العملاء المحتملين وميزة إدارة العملاء في مساحة ليوان.' },
  sales_request_refused: { title: 'تعذّر تسليم طلب عرض سعر من التجربة', todo: 'راجع مدخل طلبات المبيعات والحقول المطلوبة في مساحة ليوان. لا يحتوي التنبيه بيانات الزائر.' },
  lead_window_closed: { title: 'بيانات تجربة لم تصل إلى مساحة ليوان', todo: 'تأكد أن مساحة ليوان تعمل وتقبل طلبات التجربة.' },
  drop_failing: { title: 'تعذّر حذف قاعدة تجربة', todo: 'راجع سبب فشل الحذف على الخادم. تبقى خانتها محجوزة حتى تُحذف.' },
} as const
type DemoAlertCause = keyof typeof CAUSES

/** One owner alert a day for each cause, delivered by the vendor alerts. `detail` is a code, a slug or a count, never visitor data. */
export async function raiseDemoAlert(db: Pick<PoolClient, 'query'>, cause: DemoAlertCause, detail: string): Promise<void> {
  const day = (await db.query<{ day: string }>("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS day")).rows[0]!.day
  const { title, todo } = CAUSES[cause]
  await enqueueOutbox(db, { kind: VENDOR_ALERT_KIND, aggregate_id: 'demo', dedupe_key: `demo:${cause}:${day}`, payload: { event: 'attention', title, lines: [detail], todo, link: null } })
}
