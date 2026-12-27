import {
  MeSchema,
  ProductPickListSchema,
  SubscriptionContractSchema,
  type Subscription,
  type SubscriptionContract,
  type SubscriptionLogRow,
  type SubscriptionSummary,
  type SubscriptionsSettings,
} from '@liwan/contracts'
import { me } from '../fixtures/pmo'

// The wire shapes the subscriptions stories share: a founding subscription, an active one with its first charge settled,
// the same one overdue, a suspended one and an ended one; the list rows, the log and the settings.
const seller = { id: 7, name: 'مها الثبيتي' }
const customer = { id: 2, name: 'مؤسسة النخيل' }

export const SUBSCRIPTIONS_ALL = ['subscriptions.read', 'subscriptions.manage', 'subscriptions.activate', 'subscriptions.end', 'subscriptions.settings.manage']
export const subscriptionsMeWith = (capabilities: string[]) => MeSchema.parse({ ...me, capabilities, home_capabilities: capabilities })

const currency = { id: 2, name: 'SAR', symbol: 'ر.س' }
const pick = (id: number, name: string, code: string, unit: number) => ({ id, name, code, type: 'service', unit_price: unit, amount_untaxed: unit, amount_tax: unit * 0.15, amount_total: unit * 1.15, currency })
export const subscriptionProductPicks = ProductPickListSchema.parse({ items: [pick(21, 'تطبيق إدارة العملاء', 'LIWAN-CRM', 90), pick(22, 'تطبيق الموارد البشرية', 'LIWAN-HR', 400)], total: 2 })

const lines: Subscription['lines'] = [
  { id: 11, product_id: 21, product_code: 'LIWAN-CRM', product_name: 'تطبيق إدارة العملاء', quantity: 10, unit_price: 90, free_until: null, usage_used: 0, usage_limit: 0, options: [] },
  { id: 12, product_id: 22, product_code: 'LIWAN-HR', product_name: 'تطبيق الموارد البشرية', quantity: 1, unit_price: 400, free_until: '2026-12-31', usage_used: 0, usage_limit: 0, options: ['hr.attendance', 'hr.leave', 'hr.payroll'] },
]

export const foundingSubscription: Subscription = {
  id: 1, reference: 'SUB/2026/00001', status: 'founding', cycle: 'monthly', external_ref: null, customer,
  founding_ends_on: '2027-01-15', renewal_date: '2027-01-15', covered_until: null, renewal_stopped: false, overdue: false,
  currency: 'SAR', amount: 1300, revision: 3, updated_at: '2026-12-20T09:00:00Z',
  seller, admin: { name: 'منى العتيبي', login: 'mona@alnakheel.example' },
  paid_until: null, anchor_date: null, grace_ends_on: null, suspension_ends_on: null, ended_on: null,
  delivery_state: 'pending', delivery_reason: null, workspace_url: null, workspace_slug: null,
  usage_reported_at: null, delivery_failed_at: null, refund_due_at: null,
  lines, charges: [], refund: { allowed: true, reason: 'within_founding' }, created_at: '2026-12-18T08:00:00Z', today: '2026-12-22',
  // Nothing is settled by hand before the first billing day.
  settle_period: null,
}

const firstCharge: Subscription['charges'][number] = {
  id: 31, sequence: 0, period_start: '2026-11-01', period_end: '2026-11-30', due_on: '2026-11-01',
  invoice_id: 9001, invoiced_on: '2026-11-01', settlement: 'paid', settled_on: '2026-11-03', refunded_on: null,
  lines: [{ product_code: 'LIWAN-CRM', quantity: 10, unit_price: 90 }, { product_code: 'LIWAN-HR', quantity: 1, unit_price: 400 }],
}

export const activeSubscription: Subscription = {
  ...foundingSubscription, id: 2, reference: 'SUB/2026/00002', status: 'active', founding_ends_on: '2026-11-01', renewal_date: '2026-12-01',
  covered_until: '2026-11-30', paid_until: '2026-11-30', anchor_date: '2026-11-01', delivery_state: 'delivered', workspace_url: 'https://alnakheel.example.test', workspace_slug: 'alnakheel',
  charges: [firstCharge], refund: { allowed: false, reason: 'after_founding' },
  // Still covered on its own day, so there is nothing to settle.
  today: '2026-11-22',
  usage_reported_at: '2026-11-21T18:30:00Z', lines: [{ ...lines[0]!, usage_used: 7, usage_limit: 10 }, { ...lines[1]!, usage_used: 1 }],
}

export const overdueSubscription: Subscription = {
  ...activeSubscription, id: 3, reference: 'SUB/2026/00003', overdue: true, grace_ends_on: '2026-12-08', today: '2026-12-05',
  charges: [firstCharge, { ...firstCharge, id: 32, sequence: 1, period_start: '2026-12-01', period_end: '2026-12-31', due_on: '2026-12-01', settlement: null, settled_on: null }],
  settle_period: { period_start: '2026-12-01', period_end: '2026-12-31' },
}

export const suspendedSubscription: Subscription = {
  ...overdueSubscription, id: 4, reference: 'SUB/2026/00004', status: 'suspended', overdue: false, grace_ends_on: null, suspension_ends_on: '2027-01-07', today: '2026-12-22',
  delivery_state: 'failed', delivery_reason: 'founding_failed',
  delivery_failed_at: '2026-12-15T07:00:00Z', refund_due_at: '2026-12-18T07:00:00Z',
  // A suspended subscription is settled from the day it is activated: one cycle from `today`.
  settle_period: { period_start: '2026-12-22', period_end: '2027-01-21' },
}

export const endedSubscription: Subscription = {
  ...activeSubscription, id: 5, reference: 'SUB/2026/00005', status: 'ended', renewal_date: null, ended_on: '2026-12-10', renewal_stopped: true, today: '2026-12-22',
  refund: { allowed: true, reason: 'payment_on_ended' },
}

const summary = ({ seller: _seller, admin: _admin, paid_until: _paid, anchor_date: _anchor, grace_ends_on: _grace, suspension_ends_on: _suspension, ended_on: _ended, delivery_state: _state, delivery_reason: _reason, workspace_url: _url, workspace_slug: _slug, usage_reported_at: _usage, delivery_failed_at: _failed, refund_due_at: _refundDue, lines: _lines, charges: _charges, refund: _refund, created_at: _created, today: _today, settle_period: _settle, ...rest }: Subscription): SubscriptionSummary => rest
export const subscriptionRows: SubscriptionSummary[] = [
  summary(foundingSubscription), summary(activeSubscription), summary(overdueSubscription), summary(suspendedSubscription),
  { ...summary(endedSubscription), renewal_stopped: true },
]

export const subscriptionLog: SubscriptionLogRow[] = [
  { id: 4, kind: 'delivery', from_status: 'pending', to_status: 'delivered', old_date: null, new_date: null, detail: null, trigger: 'system', reason: null, user: null, at: '2026-12-20T09:05:00Z', charge_id: null, revision_after: 4 },
  { id: 3, kind: 'founding_end', from_status: null, to_status: null, old_date: '2027-01-01', new_date: '2027-01-15', detail: null, trigger: 'seller', reason: 'العميل طلب أسبوعين إضافيين للتجهيز.', user: seller, at: '2026-12-20T09:00:00Z', charge_id: null, revision_after: 3 },
  { id: 2, kind: 'line', from_status: null, to_status: null, old_date: null, new_date: null, detail: 'LIWAN-CRM: quantity 5 -> 10', trigger: 'seller', reason: 'زيادة عدد المستخدمين.', user: seller, at: '2026-12-19T10:30:00Z', charge_id: null, revision_after: 2 },
  { id: 1, kind: 'created', from_status: null, to_status: 'founding', old_date: null, new_date: null, detail: null, trigger: 'seller', reason: null, user: seller, at: '2026-12-18T08:00:00Z', charge_id: null, revision_after: 1 },
]

export const subscriptionsSettings: SubscriptionsSettings = {
  grace_days: 7, suspension_days: 30, default_cycle: 'monthly', default_founding_days: 14, one_live_per_customer: true,
  customer_notices_enabled: true, founding_notice_days_first: 7, founding_notice_days_second: 1,
  suspension_notice_days_first: 3, suspension_notice_days_second: 1, can_manage: true, revision: 3,
}

export const customerPicks = [
  { id: 1, name: 'منى العتيبي', is_company: false, phone_last4: '0001' },
  { id: 2, name: 'مؤسسة النخيل', is_company: true, phone_last4: '0002' },
]

export const signedContract: SubscriptionContract = SubscriptionContractSchema.parse({
  order: { id: 42, number: 'S00042', state: 'confirmed' },
  cycle: 'monthly',
  founding_ends_on: '2027-01-01',
  currency: 'SAR',
  amount_total: 1495,
  prepaid: 1495,
  answer: 'accepted',
  answered_at: '2026-12-18T07:45:00Z',
  signed_by: 'منى العتيبي',
  signed_at: '2026-12-18T07:45:00Z',
  signature_method: 'drawn',
})
