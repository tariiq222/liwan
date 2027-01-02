import { MeSchema, type SalesCustomerAnswer, type SalesOrder, type SalesOrderDelivery, type SalesOrderInvoicing, type SalesOrderListItem, type SalesOrderPayment, type SalesOrderSubscription, type SalesPublicPayment, type SalesPublicQuotation, type SalesSettings, type SalesSubscriptionTerms } from '@liwan/contracts'
import { me } from '../fixtures/pmo'

// The wire shapes the sales stories share: a draft quotation, a confirmed order, a cancelled one and an online order.
const currency = { id: 2, name: 'SAR', symbol: 'ر.س' }
const ALL_ACTIONS_OFF = { edit: false, confirm: false, cancel: false, reopen: false, lock: false, unlock: false, duplicate: true, assign: true, send: false }

export const draftOrder: SalesOrder = {
  id: 1, number: 'S00001', state: 'draft', locked: false, expired: false, source: 'staff', customer_answer: null, customer: { id: 2, name: 'مؤسسة النخيل' },
  salesperson: { id: 2, name: 'Admin', user_id: 2 }, validity_date: '2026-12-14', date: '2026-11-14T08:00:00Z',
  terms: 'الأسعار شاملة التوصيل داخل المدينة.', currency, amount_untaxed: 216, amount_tax: 32.4, amount_total: 248.4,
  lines: [
    { id: 11, kind: 'section', product: null, name: 'الباقات', quantity: 0, unit: null, unit_price: 0, discount_percent: 0, amount_untaxed: 0, amount_tax: 0, amount_total: 0 },
    { id: 12, kind: 'product', product: { id: 1, name: 'باقة أساسية' }, name: 'باقة أساسية', quantity: 2, unit: 'وحدة', unit_price: 120, discount_percent: 10, amount_untaxed: 216, amount_tax: 32.4, amount_total: 248.4 },
    { id: 13, kind: 'note', product: null, name: 'يبدأ الاشتراك من أول الشهر.', quantity: 0, unit: null, unit_price: 0, discount_percent: 0, amount_untaxed: 0, amount_tax: 0, amount_total: 0 },
  ],
  actions: { ...ALL_ACTIONS_OFF, edit: true, confirm: true, cancel: true, send: true },
  resend_refused: false,
  support_refused: false,
}
export const confirmedOrder: SalesOrder = { ...draftOrder, id: 2, number: 'S00002', state: 'confirmed', actions: { ...ALL_ACTIONS_OFF, cancel: true, lock: true } }
export const onlineOrder: SalesOrder = { ...draftOrder, id: 4, number: 'S00004', state: 'confirmed', locked: true, source: 'online', salesperson: null, validity_date: null, terms: '', actions: { ...ALL_ACTIONS_OFF, assign: false } }

export const waitingAnswer: SalesCustomerAnswer = { mode: 'accept_and_sign', acceptance_confirms: false, answer: null, answered_at: null, signed_by: null, signature_method: null, decline_reason: null }
export const acceptedAnswer: SalesCustomerAnswer = { ...waitingAnswer, answer: 'accepted', answered_at: '2026-11-15T10:20:00Z', signed_by: 'منى العتيبي', signature_method: 'drawn' }
export const declinedAnswer: SalesCustomerAnswer = { ...waitingAnswer, answer: 'declined', answered_at: '2026-11-15T10:20:00Z', decline_reason: 'السعر أعلى من ميزانيتنا هذا الشهر.' }
export const sentOrder: SalesOrder = { ...draftOrder, state: 'sent', customer_answer: waitingAnswer, actions: { ...ALL_ACTIONS_OFF, confirm: true, cancel: true, reopen: true, send: true } }

const item = ({ lines: _lines, actions: _actions, resend_refused: _refused, support_refused: _support, ...rest }: SalesOrder): SalesOrderListItem => rest
export const orders: SalesOrderListItem[] = [item(draftOrder), item(confirmedOrder), { ...item(draftOrder), id: 3, number: 'S00003', state: 'cancelled' }, item(onlineOrder), { ...item(sentOrder), id: 5, number: 'S00005' }, { ...item(sentOrder), id: 6, number: 'S00006', expired: true, validity_date: '2026-11-01' }]

export const salesSettings: SalesSettings = { visibility: 'own', validity_days: 30, discount_limit_percent: 20, default_terms: 'الأسعار شاملة التوصيل داخل المدينة.', customer_answer: 'accept', acceptance_confirms: false, answered_resend: 'allow', signature_methods: 'draw_or_type', revision: 3, can_manage: true }
/** The settings of a tenant that can take payments: new quotations ask for nothing, and a percentage asks for half. */
export const salesSettingsWithPayment: SalesSettings = { ...salesSettings, payment_to_confirm: 'off', prepayment_percent: 50 }
/** A sent quotation that asks for 40% of its total (the draft order's total is 248.40), waiting for the customer to pay. */
export const orderPayment: SalesOrderPayment = {
  mode: 'percent', percent: 40, currency: 'SAR', amount_required: 99.36, amount_received: 0, amount_due: 99.36, amount_to_refund: 0, amount_refundable: 0, can_refund: false,
  status: 'payable', link: 'ready', held: null, needs_attention: false, attention: null,
}
export const publicPayment: SalesPublicPayment = { percent: 40, amount: 99.36, currency: 'SAR', pay_url: '/pay/order/5?access_token=8f1c0c1e-6a52-4d57-9d6b-2f2b2f0f4d2a', state: 'payable' }
export const salespeople = [{ id: 2, name: 'Admin', user_id: 2 }, { id: 7, name: 'مها الثبيتي', user_id: 7 }]
export const customerPicks = [
  { id: 1, name: 'منى العتيبي', is_company: false, phone_last4: '0001' },
  { id: 2, name: 'مؤسسة النخيل', is_company: true, phone_last4: '0002' },
  { id: 3, name: 'خالد الشهري', is_company: false, phone_last4: null },
]

export const SALES_ALL = ['sales.read', 'sales.quotations.manage', 'sales.orders.confirm', 'sales.discounts.approve', 'sales.documents.assign', 'sales.settings.manage']
export const meWith = (capabilities: string[]) => MeSchema.parse({ ...me, capabilities, home_capabilities: capabilities })

/** The quotation as its customer reads it at the link: sent, open for an answer, with a section, a product and a note. */
export const publicQuote: SalesPublicQuotation = {
  id: 5, number: 'S00005', state: 'sent', expired: false, company_name: 'مؤسسة ليوان',
  company_contact: { phone: '+966110000000', email: 'sales@liwan.example' },
  company_vat: '300000000000003', company_registry: '1010000001', subscription_terms: null,
  customer_name: 'مؤسسة النخيل', date: '2026-11-14T08:00:00Z', validity_date: '2026-12-14',
  terms: 'الأسعار شاملة التوصيل داخل المدينة.\nالدفع خلال 30 يومًا من تاريخ التأكيد.', currency,
  amount_untaxed: 216, amount_tax: 32.4, amount_total: 248.4, tax_applies: true,
  lines: draftOrder.lines.map(({ id: _id, product: _product, ...line }) => line),
  answer_mode: 'accept', signature_methods: 'draw_or_type', answer: null, answered_at: null, signed_by: null, can_accept: true, can_decline: true,
}

/** The settings of a tenant that has CRM: an order wins its opportunity when confirmed, for the untaxed total. */
export const salesSettingsWithOpportunity: SalesSettings = { ...salesSettings, opportunity_win: 'order_confirmed', opportunity_win_amount: 'untaxed' }
/** The opportunity a quotation was written from, as the order page names it. */
export const orderOpportunity = { id: 5, contact_name: 'فهد الحربي', status: 'pending', active: true } as const

/** The settings of a tenant that has Finance: a confirmed order may be invoiced in advance. */
export const salesSettingsWithInvoicing: SalesSettings = { ...salesSettings, invoice_down_payment: 'allow', invoice_actor: 'owner' }
/** The invoicing of the confirmed order (total 248.40): a down payment of 30% posted and paid in part, a final invoice in draft. */
export const orderInvoicing: SalesOrderInvoicing = {
  status: 'invoiced', amount_invoiced: 74.52, amount_credited: 0, amount_drafted: 173.88, amount_to_invoice: 0, amount_paid: 40,
  invoices: [
    { id: 9002, number: null, state: 'draft', kind: 'invoice', payment_state: 'not_paid', invoice_date: null, invoice_date_due: '2026-12-15', amount_total: 173.88, amount_residual: 173.88, currency: 'SAR' },
    { id: 9001, number: 'INV/2026/00041', state: 'posted', kind: 'down_payment', payment_state: 'partial', invoice_date: '2026-11-15', invoice_date_due: '2026-12-15', amount_total: 74.52, amount_residual: 34.52, currency: 'SAR' },
  ],
  can_invoice: false, can_down_payment: false,
}
/** A confirmed order with nothing invoiced yet, whose caller may invoice it whole or in advance. */
export const orderReadyToInvoice: SalesOrderInvoicing = { status: 'to_invoice', amount_invoiced: 0, amount_credited: 0, amount_drafted: 0, amount_to_invoice: 248.4, amount_paid: 0, invoices: [], can_invoice: true, can_down_payment: true }

/** The settings of a tenant that has Inventory but makes no deliveries yet. */
export const salesSettingsWithDelivery: SalesSettings = { ...salesSettings, delivery_mode: 'none', goods_invoice_policy_default: 'ordered', can_manage_delivery: true }
/** The deliveries of the confirmed order, asked for and half done: one delivery order ready, 4 of 10 pieces delivered. */
export const orderDelivery: SalesOrderDelivery = {
  status: 'partial',
  lines: [
    { line_id: 12, product: { id: 1, name: 'زيت زيتون 1 لتر' }, ordered: 10, delivered: 4 },
    { line_id: 14, product: { id: 2, name: 'عسل سدر 500 جم' }, ordered: 6, delivered: 6 },
  ],
  pickings: [
    { id: 31, name: 'WH/OUT/00007', state: 'assigned' },
    { id: 28, name: 'WH/OUT/00005', state: 'done' },
  ],
  can_deliver: false,
}
/** A confirmed order whose goods have no delivery yet, for a caller who may create it. */
export const orderReadyToDeliver: SalesOrderDelivery = {
  status: 'to_create',
  lines: orderDelivery.lines.map(line => ({ ...line, delivered: 0 })),
  pickings: [],
  can_deliver: true,
}

/** Subscription terms attached to the draft quotation (`liwan_sales_subscriptions`). */
export const orderSubscriptionTerms: SalesSubscriptionTerms = {
  cycle: 'monthly',
  founding_ends_on: '2027-01-15',
  admin_name: 'سارة القحطاني',
  admin_login: 'sara@nakheel.sa',
  workspace_slug: 'al-nakheel',
  currency: 'SAR',
  lines: [
    { product_id: 1, name: 'باقة أساسية', quantity: 2, unit_price: 108 },
  ],
}
export const orderSubscription: SalesOrderSubscription = { terms: orderSubscriptionTerms, problem: null, subscription: null }
export const orderSubscriptionWithProblem: SalesOrderSubscription = {
  terms: orderSubscriptionTerms,
  problem: { reason: 'customer_has_live_subscription', message: 'this customer already has a live subscription' },
  subscription: null,
}
export const orderSubscriptionOpened: SalesOrderSubscription = {
  terms: { ...orderSubscriptionTerms, admin_name: null, admin_login: null, workspace_slug: null },
  problem: null,
  subscription: { id: 12, reference: 'SUB-00012', status: 'founding' },
}
