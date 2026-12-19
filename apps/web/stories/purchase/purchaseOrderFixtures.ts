import { MeSchema, type PurchaseOrder, type PurchaseOrderActions, type PurchaseOrderListItem } from '@liwan/contracts'
import { me } from '../fixtures/pmo'

// The wire shapes the purchase order stories share: a draft, an order waiting for approval, a partly received order and a
// cancelled one, each with the actions the server would report for it.
const currency = { id: 2, name: 'SAR', symbol: 'ر.س' }
const NO_ACTIONS: PurchaseOrderActions = { edit: false, submit_approval: false, withdraw_approval: false, approve: false, reject: false, confirm: false, cancel: false, receive: false }
const NO_APPROVAL: PurchaseOrder['approval'] = { required: false, state: null, request_id: null, last_decision: null }

export const draftOrder: PurchaseOrder = {
  id: 1, number: 'P00001', state: 'draft', vendor: { id: 2, name: 'مؤسسة النخيل للتوريدات' }, currency,
  order_date: '2026-12-01T08:00:00Z', expected_date: '2026-12-10', vendor_reference: 'QT-4471', note: 'التسليم إلى المستودع الرئيسي.',
  amount_untaxed: 1250, amount_total: 1250, receipt_status: 'none', billing_status: 'none',
  lines: [
    { id: 11, product: { id: 3, name: 'ورق A4' }, description: 'ورق A4', quantity: 100, unit: 'علبة', unit_price: 12.5, subtotal: 1250, received_quantity: 0, billed_quantity: 0 },
  ],
  receipts: [], approval: NO_APPROVAL, actions: { ...NO_ACTIONS, edit: true, confirm: true, cancel: true }, revision: 1,
}

export const pendingOrder: PurchaseOrder = {
  ...draftOrder, id: 2, number: 'P00002', state: 'pending_approval', amount_untaxed: 48000, amount_total: 48000,
  lines: [{ ...draftOrder.lines[0]!, id: 21, quantity: 3840, subtotal: 48000 }],
  approval: { required: true, state: 'pending', request_id: 9, last_decision: null },
  actions: { ...NO_ACTIONS, approve: true, reject: true, withdraw_approval: true, cancel: true },
}

export const rejectedOrder: PurchaseOrder = {
  ...pendingOrder, id: 3, number: 'P00003', state: 'draft',
  approval: { required: true, state: 'rejected', request_id: 9, last_decision: { decision: 'rejected', comment: 'السعر أعلى من عرض المورّد الثاني.', decided_by: { id: 4, name: 'سارة القحطاني', user_id: 4 }, decided_at: '2026-12-03T09:30:00Z' } },
  actions: { ...NO_ACTIONS, edit: true, submit_approval: true, cancel: true },
}

export const receivableOrder: PurchaseOrder = {
  ...draftOrder, id: 4, number: 'P00004', state: 'confirmed', receipt_status: 'partial', billing_status: 'none',
  amount_untaxed: 1880, amount_total: 1880,
  lines: [
    { id: 41, product: { id: 3, name: 'ورق A4' }, description: 'ورق A4', quantity: 100, unit: 'علبة', unit_price: 12.5, subtotal: 1250, received_quantity: 40, billed_quantity: 0 },
    { id: 42, product: { id: 5, name: 'أقلام جاف' }, description: 'أقلام جاف زرقاء', quantity: 50, unit: 'علبة', unit_price: 12.6, subtotal: 630, received_quantity: 50, billed_quantity: 0 },
  ],
  receipts: [
    { id: 7, name: 'WH/IN/00007', state: 'received', received_at: '2026-12-05T10:00:00Z' },
    { id: 8, name: 'WH/IN/00008', state: 'expected', received_at: null },
  ],
  actions: { ...NO_ACTIONS, receive: true, cancel: false },
}

export const cancelledOrder: PurchaseOrder = { ...draftOrder, id: 5, number: 'P00005', state: 'cancelled', actions: NO_ACTIONS }

const item = ({ note: _note, lines: _lines, receipts: _receipts, approval: _approval, actions: _actions, revision: _revision, ...rest }: PurchaseOrder): PurchaseOrderListItem => rest
export const orders: PurchaseOrderListItem[] = [draftOrder, pendingOrder, receivableOrder, cancelledOrder, { ...receivableOrder, id: 6, number: 'P00006', receipt_status: 'full', billing_status: 'to_bill' }].map(item)

export const vendorPicks = [
  { id: 1, name: 'مؤسسة النخيل للتوريدات', is_company: true, phone_last4: '0002' },
  { id: 2, name: 'شركة الأفق للمستلزمات', is_company: true, phone_last4: '0044' },
  { id: 3, name: 'خالد الشهري', is_company: false, phone_last4: null },
]
export const PURCHASE_ALL = ['purchase.orders.read', 'purchase.orders.manage', 'purchase.orders.approve', 'purchase.receipts.manage', 'customers.read', 'products.read']
export const meWith = (capabilities: string[]) => MeSchema.parse({ ...me, capabilities, home_capabilities: capabilities })
