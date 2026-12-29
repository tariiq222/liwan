// A scratch control-plane database seeded with one record of every kind the billing archive handles, a throwaway
// read-only role with column grants only, and the secrets the archive must never contain.
import { createHash, randomUUID } from 'node:crypto'
import { Client, Pool } from 'pg'
import { migrate } from '../db.js'
import { grantStatements } from '../billing-archive/grants.js'
import { url } from './commercial-helpers.js'

export const uuid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
export const ID = {
  tenant: uuid(1), customer: uuid(2), customer2: uuid(3), subscription: uuid(10), revision: uuid(11), quote: uuid(12), plan: uuid(13), planRevision: uuid(14), draftPlanRevision: uuid(15),
  bundle: uuid(16), bundleRevision: uuid(17), policy: uuid(18), release: uuid(19),
  orderPaid: uuid(20), orderNoInvoice: uuid(21), orderVoid: uuid(22),
  invoicePaid: uuid(30), invoiceVoid: uuid(31), invoiceCredit: uuid(32), invoiceOpen: uuid(33), invoiceDraft: uuid(34), invoiceBig: uuid(35),
  attemptLive: uuid(40), attemptSimulator: uuid(41), attemptTransfer: uuid(42), attemptDraft: uuid(43),
  eventBound: uuid(50), eventUnbound: uuid(51), eventDraft: uuid(52),
  method: uuid(60), receipt: uuid(70), receiptDeleted: uuid(71), receiptDraft: uuid(72),
  adjustmentCredit: uuid(80), adjustmentRefund: uuid(81),
  outboxRefund: uuid(90), outboxIntervention: uuid(91), outboxOther: uuid(92), outboxToken: uuid(93),
  auditStep: uuid(100), auditSettings: uuid(101), auditOther: uuid(102), auditMetadata: uuid(103),
  auditGrant: uuid(104), auditAdopted: uuid(105), auditSuspended: uuid(106), auditActivated: uuid(107),
  sourceTenant: uuid(4), sourceRelease: uuid(301), sourceRevision: uuid(302), sourceSwitch: uuid(303), activationAutomatic: uuid(304), activationManual: uuid(305), sourceIssue: uuid(306), sourceIssueResolved: uuid(307), sourceIssueModule: uuid(308), sourceIssueChanged: uuid(309),
}
/** Values that must never appear in any data file of an archive. */
export const SECRETS = {
  callbackSecret: 'cb_secret_FIXTURE_0123456789abcdefghijklmnop',
  redirectToken: 'FIXTURE_REDIRECT_SESSION_TOKEN',
  adminLogin: 'fixture-admin-login@secret.example',
  adminName: 'Fixture Secret Administrator',
  outboxError: 'FIXTURE_OUTBOX_ERROR_TEXT',
  operatorNote: 'FIXTURE_OPERATOR_NOTE',
  deletionCodeHash: 'fixture-code-hash',
  evidence: 'FIXTURE_DELETION_EVIDENCE',
  hostReceipt: 'FIXTURE_HOST_RECEIPT',
  portalToken: 'FIXTURE_PORTAL_TOKEN',
  sourceAdminName: 'Fixture Source Administrator',
  sourceAdminLogin: 'fixture-source-admin@secret.example',
  sourcePhone: '+966511111111',
  sourceEmail: 'fixture-contact@secret.example',
  sourceStreet: 'Fixture Contact Street',
  sourceLogo: 'https://logo.example.test/FIXTURE_LOGO',
  workspaceHost: 'fixture-workspace-host.example',
  foundingTeamLogin: 'fixture-founding-team@secret.example',
  foundingPhone: '+966522222222',
  foundingSha256: 'fd'.repeat(32),
}
/** Excluded column names an archive's data files must not carry (the manifest and schema.json name them on purpose). */
/** The provider's intent id of the live form attempt: archived on purpose (it pays nothing without the vendor's keys). */
export const INTENT_REF = 'pi_FIXTURE_INTENT_REF'
export const WITHHELD_NAMES = ['callback_secret', 'redirect_url', 'provider_token', 'token_fingerprint', 'exp_month', 'exp_year', 'admin_login', 'admin_name', 'code_hash', 'evidence', 'customer_portal_url', 'workspace_url', 'founding_sha256']
export const RECEIPT_BYTES = Buffer.from('%PDF-1.4 fixture receipt')
export const TOKEN_BOX = Buffer.concat([Buffer.from([5]), Buffer.from('ring1', 'latin1'), Buffer.alloc(12, 7), Buffer.alloc(16, 9), Buffer.from('FIXTURE_SEALED_TOKEN_BODY')])
export const sha256 = (data: Buffer | string) => createHash('sha256').update(data).digest('hex')

export const hasDatabase = Boolean(url)
const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }

export type FixtureDb = { name: string; url: string; pool: Pool; readerUrl: string; reader: string; cleanup: () => Promise<void> }

async function seed(client: Client) {
  // Triggers and foreign keys are off for the seeding session: the fixture fixes ids, numbers and timestamps itself.
  await client.query("SET session_replication_role = 'replica'")
  const q = (sql: string, params: unknown[] = []) => client.query(sql, params)
  await q("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Fixture Tenant','saas','dedicated_managed','target-1',false)", [ID.tenant])
  await q('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login,enrollment_request_id) VALUES($1,$2,$3,$4,$5,$6),($7,$8,NULL,NULL,NULL,NULL)',
    [ID.customer, 'Fixture Customer Co', ID.tenant, SECRETS.adminName, SECRETS.adminLogin, randomUUID(), ID.customer2, 'Second Customer'])
  await q("UPDATE billing_settings SET seller_legal_name_en='Fixture Seller Co', seller_legal_name_ar='شركة البائع', seller_commercial_registration='1010000000', seller_address='1 Fixture Street', seller_city='Riyadh', seller_country='SA', seller_email='billing@seller.example', seller_phone='+966500000000', bank_iban='SA0380000000608010167519', updated_by='fixture'")
  // catalog
  await q("INSERT INTO pricing_policy_revisions(id,timezone,rounding,tax_kind,tax_rate_bps,currency,approval_note) VALUES($1,'Asia/Riyadh','half_up_per_line','vat_exclusive',1500,'SAR','fixture')", [ID.policy])
  await q('INSERT INTO commercial_plans(id) VALUES($1)', [ID.plan])
  await q('INSERT INTO commercial_bundles(id) VALUES($1)', [ID.bundle])
  await q("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,'fixture-1','published','{}',$2)", [randomUUID(), sha256('x')])
  await q(`INSERT INTO catalog_releases(id,catalog_version,applications,base_modules,source_digest,artifact_digest) VALUES($1,'fixture-1',$2,'["liwan_core"]',$3,$3)`,
    [ID.release, JSON.stringify([{ id: 'crm', name_ar: 'ع', name_en: 'CRM', modules: ['liwan_crm'], requires_apps: [], conflicts_with_apps: [], selectable: true, sellable: true, features: [{ key: 'crm.enabled', kind: 'boolean', selectable: false, requires: [], enforcement_refs: ['x'] },
      { key: 'crm.import', kind: 'boolean', selectable: true, requires: [], enforcement_refs: [], parent: 'crm.enabled' }] }]), sha256('r')])
  const price = [{ cadence: { unit: 'month', count: 1 }, amount: { currency: 'SAR', exponent: 2, minor: 10000 } }]
  const planCols = `id,plan_id,version,name,audience,term_months,currency,prices,platform_limits,included_bundle_revision_ids,optional_bundle_revision_ids,included_extra_branches,extra_branch_prices,policy_revision_id,trial_days,grace_days,auto_suspend,auto_renew_allowed,content_digest,status,validated_digest,published_at,available`
  const planValues = (id: string, version: number, status: string) => [id, ID.plan, version, 'Fixture plan', JSON.stringify({ kind: 'public' }), 12, 'SAR', JSON.stringify(price), JSON.stringify({ 'users.limit': 5 }), '[]', '[]', 0, '[]', ID.policy, 14, 7, true, true, 'd'.repeat(64),
    status, status === 'draft' ? null : 'd'.repeat(64), status === 'published' ? new Date('2026-11-01T00:00:00Z') : null, status === 'published']
  await q(`INSERT INTO plan_revisions(${planCols}) VALUES(${Array.from({ length: 23 }, (_, i) => `$${i + 1}`).join(',')})`, planValues(ID.planRevision, 1, 'published'))
  await q(`INSERT INTO plan_revisions(${planCols}) VALUES(${Array.from({ length: 23 }, (_, i) => `$${i + 1}`).join(',')})`, planValues(ID.draftPlanRevision, 2, 'draft'))
  await q(`INSERT INTO bundle_revisions(id,bundle_id,version,name,description,audience,catalog_release_id,selections,domain_limits,prices,content_digest,status,validated_digest,published_at,available)
    VALUES($1,$2,1,'Fixture bundle','',$3,$4,$5,'{}',$6,$7,'published',$7,'2026-11-01T00:00:00Z',true)`,
  [ID.bundleRevision, ID.bundle, JSON.stringify({ kind: 'public' }), ID.release, JSON.stringify([{ app_id: 'crm', feature_keys: ['crm.enabled'] }]), JSON.stringify(price), 'e'.repeat(64)])
  await q("INSERT INTO revision_references(revision_id,revision_kind,referenced_by_kind,referenced_by_id) VALUES($1,'plan','subscription',$2)", [ID.planRevision, ID.subscription])
  // subscription, quote, revision
  const quote = { id: ID.quote, customer_id: ID.customer, subscription_id: ID.subscription, expected_subscription_revision: 0, plan_revision_id: ID.planRevision, bundle_revision_ids: [ID.bundleRevision], terms_revision_id: null,
    entitlement_digest: 'a'.repeat(64), requested_extra_branches: 0, requested_users: 5, requested_storage_mb: 0, cadence: { unit: 'month', count: 1 }, effective_date: '2026-12-01', policy_revision_id: ID.policy,
    lines: [{ key: 'base', kind: 'base', timing: 'now', description: 'Base', quantity: 1, amount: { currency: 'SAR', exponent: 2, minor: 10000 }, period_start: '2026-12-01', period_end: '2026-12-31', source_revision_id: ID.planRevision }],
    due_now: { currency: 'SAR', exponent: 2, minor: 11500 }, next_renewal: { currency: 'SAR', exponent: 2, minor: 11500 }, next_renewal_at: '2026-12-31', expires_at: '2026-12-01T00:30:00Z', digest: 'b'.repeat(64) }
  await q("INSERT INTO commercial_quotes(id,customer_id,payload,digest,expires_at) VALUES($1,$2,$3,$4,'2026-12-01T00:30:00Z')", [ID.quote, ID.customer, JSON.stringify(quote), 'b'.repeat(64)])
  await q("INSERT INTO subscriptions(id,customer_id,tenant_id,state,revision,applied_revision_id,renewal_at,trial_paid_through,cancel_reason) VALUES($1,$2,$3,'active',1,$4,'2026-12-31',$5,NULL)",
    [ID.subscription, ID.customer, ID.tenant, ID.revision, JSON.stringify({ 'bundle:x': [{ quantity: 1, through: '2026-12-31' }] })])
  const snapshot = { customer_id: ID.customer, tenant_id: ID.tenant, plan_revision_id: ID.planRevision, bundle_revision_ids: [ID.bundleRevision], terms_revision_id: null, policy_revision_id: ID.policy, cadence: { unit: 'month', count: 1 },
    term_start: '2026-12-01', term_end: '2027-11-30', period_start: '2026-12-01', period_end: '2026-12-31', included_extra_branches: 0, extra_branch_count: 0,
    entitlement: { catalog_release_id: ID.release, modules: ['liwan_crm'], features: { 'crm.enabled': true, 'users.limit': 5 }, compiler_version: '1', digest: 'a'.repeat(64) }, quote_id: ID.quote,
    pricing: { plan_revision_id: ID.planRevision, bundle_revision_ids: [], paid_extra_branches: 0, base_minor: 10000, paid_users: 0, paid_storage_gb: 0, bundle_minor: 0, branch_unit_minor: 0, user_unit_minor: 0, storage_unit_minor: 0 } }
  await q('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [ID.revision, ID.subscription, JSON.stringify(snapshot), ID.quote])
  await q('INSERT INTO customer_terms_revisions(id,customer_id,payload,reason,created_by) VALUES($1,$2,$3,$4,$5)', [randomUUID(), ID.customer, JSON.stringify({ id: randomUUID(), customer_id: ID.customer, reason: 'negotiated', base_price: price[0], limits: { 'storage.limit_mb': null } }), 'negotiated', 'fixture'])
  await q("INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,cause,state,kept,trial_ended_at) VALUES($1,$2,'2026-12-01','trial_end','pending',$3,'2026-12-01T00:00:00Z')",
    [ID.subscription, ID.revision, JSON.stringify({ kept: { bundle_revision_ids: [], paid_users: 0, paid_storage_gb: 0, paid_extra_branches: 0 }, paid_through: {}, order_ids: [] })])
  await q("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id,operation_id) VALUES($1,$2,$3,'HQ','hq','included','active',7,'op-1')", [randomUUID(), ID.subscription, ID.tenant])
  await q('INSERT INTO branch_quote_requests(quote_id,subscription_id,adds,archive,quoted_paid,restore) VALUES($1,$2,$3,$4,0,$4)', [ID.quote, ID.subscription, JSON.stringify([{ name: 'Branch 2' }]), '[]'])
  // orders
  for (const extra of [uuid(24), uuid(25)])
    await q("INSERT INTO commercial_quotes(id,customer_id,payload,digest,expires_at) VALUES($1,$2,$3,$4,'2026-12-01T00:30:00Z')", [extra, ID.customer, JSON.stringify({ ...quote, id: extra }), 'b'.repeat(64)])
  const order = (id: string, state: string, due: number, quoteId: string) => q(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent)
    VALUES($1,$2,$3,'new',$4,$5,$6,'applied',$7,$8,$9,'SAR',2)`, [id, ID.customer, ID.subscription, quoteId, ID.revision, state, `idem-${id}`, 'c'.repeat(64), due])
  await order(ID.orderPaid, 'paid', 11500, ID.quote)
  await order(ID.orderNoInvoice, 'awaiting_payment', 5000, uuid(24))
  await order(ID.orderVoid, 'not_required', 0, uuid(25))
  // invoices: a paid one with lines and tax, void, credit pending, open (with due extension and a claim), a draft and one above 2^53
  const invoice = (id: string, number: string | null, order: string | null, status: string, subtotal: string, tax: string, total: string, extra: Record<string, unknown> = {}) =>
    q(`INSERT INTO invoices(id,number,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at,paid_at,created_at,seller)
      VALUES($1,$2,$3,$4,$5,'initial',$6,'SAR',2,$7,$8,$9,'2026-12-01','2026-12-31',$10,$11,$12,$13,$14)`,
    [id, number, ID.customer, ID.subscription, order, status, subtotal, tax, total, extra.issued_at ?? null, extra.due_at ?? null, extra.paid_at ?? null, extra.created_at ?? '2026-12-01T09:00:00Z', extra.seller ?? null])
  const seller = { legal_name_ar: 'شركة البائع', legal_name_en: 'Fixture Seller Co', commercial_registration: '1010000000', address: '1 Fixture Street', city: 'Riyadh', country: 'SA', email: 'billing@seller.example', phone: '+966500000000' }
  await invoice(ID.invoicePaid, 'NSQ-2026-000001', ID.orderPaid, 'paid', '9000', '1350', '10350', { issued_at: '2026-12-01T09:00:00.123456Z', due_at: '2026-12-08T09:00:00Z', paid_at: '2026-12-02T10:30:00.654321Z', created_at: '2026-12-01T09:00:00.123456Z', seller: JSON.stringify(seller) })
  await invoice(ID.invoiceVoid, 'NSQ-2026-000002', ID.orderVoid, 'void', '9007199254740993', '0', '9007199254740993', { issued_at: '2026-12-03T09:00:00Z', due_at: '2026-12-10T09:00:00Z' })
  await invoice(ID.invoiceCredit, 'NSQ-2026-000004', null, 'credit_pending', '1000', '150', '1150', { issued_at: '2026-12-04T09:00:00Z', due_at: '2026-12-11T09:00:00Z', paid_at: '2026-12-05T09:00:00Z', seller: JSON.stringify(seller) })
  await invoice(ID.invoiceOpen, 'NSQ-2026-000005', null, 'issued', '2000', '300', '2300', { issued_at: '2026-12-06T09:00:00Z', due_at: '2026-12-13T09:00:00Z' })
  await invoice(ID.invoiceDraft, null, null, 'draft', '100', '15', '115')
  await invoice(ID.invoiceBig, 'NSQ-2027-000009', null, 'issued', '500', '0', '500', { issued_at: '2027-01-02T09:00:00Z', due_at: '2027-01-09T09:00:00Z' })
  const line = (n: number, invoiceId: string, position: number, key: string, kind: string, amount: string, unit = amount) => q(`INSERT INTO invoice_lines(id,invoice_id,position,key,kind,timing,description,quantity,unit_minor,amount_minor,currency,exponent,period_start,period_end,source_revision_id)
    VALUES($1,$2,$3,$4,$5,'now',$6,1,$7,$8,'SAR',2,'2026-12-01','2026-12-31',$9)`, [uuid(200 + n), invoiceId, position, key, kind, `line ${key}`, unit, amount, ID.planRevision])
  await line(1, ID.invoicePaid, 1, 'base', 'base', '10000'); await line(2, ID.invoicePaid, 2, 'discount', 'discount', '-1000'); await line(3, ID.invoicePaid, 3, 'tax:now', 'tax', '1350')
  await line(4, ID.invoiceVoid, 1, 'base', 'base', '9007199254740993')
  await line(5, ID.invoiceCredit, 1, 'base', 'base', '1000'); await line(6, ID.invoiceCredit, 2, 'tax:now', 'tax', '150')
  await line(7, ID.invoiceOpen, 1, 'base', 'base', '2000'); await line(8, ID.invoiceOpen, 2, 'tax:now', 'tax', '300')
  await line(9, ID.invoiceDraft, 1, 'base', 'base', '100'); await line(10, ID.invoiceDraft, 2, 'tax:now', 'tax', '15')
  await line(11, ID.invoiceBig, 1, 'base', 'base', '500')
  await q("INSERT INTO invoice_due_extensions(invoice_id,due_at,created_by) VALUES($1,'2026-12-20T09:00:00Z','fixture')", [ID.invoiceOpen])
  const adjustment = (id: string, invoiceId: string, kind: string, status: string, amount: number, cause: string, origin: string, refunded: boolean) => q(`INSERT INTO invoice_adjustments(id,invoice_id,customer_id,kind,reason,amount_minor,currency,exponent,status,created_by,refund_reference,refunded_by,refunded_at,origin,cause)
    VALUES($1,$2,$3,$4,'fixture reason',$5,'SAR',2,$6,'fixture',$7,$8,$9,$10,$11)`, [id, invoiceId, ID.customer, kind, amount, status, refunded ? 'REF-FIXTURE-1' : null, refunded ? 'fixture' : null, refunded ? '2026-12-07T09:00:00Z' : null, origin, cause])
  await adjustment(ID.adjustmentCredit, ID.invoiceCredit, 'credit_note', 'pending', 1150, 'vendor_refund', 'vendor', false)
  await adjustment(ID.adjustmentRefund, ID.invoicePaid, 'credit_note', 'refunded', 500, 'provider_refund', 'system', true)
  // payments
  await q("INSERT INTO payment_receipts(id,customer_id,invoice_id,content,media_type,size_bytes,sha256,uploaded_by) VALUES($1,$2,$3,$4,'application/pdf',$5,$6,'fixture')", [ID.receipt, ID.customer, ID.invoiceOpen, RECEIPT_BYTES, RECEIPT_BYTES.length, sha256(RECEIPT_BYTES)])
  await q("INSERT INTO payment_receipts(id,customer_id,invoice_id,content,media_type,size_bytes,sha256,uploaded_by,content_deleted_at) VALUES($1,$2,$3,NULL,'application/pdf',10,$4,'fixture','2026-12-09T00:00:00Z')", [ID.receiptDeleted, ID.customer, ID.invoicePaid, sha256('gone')])
  await q("INSERT INTO payment_receipts(id,customer_id,invoice_id,content,media_type,size_bytes,sha256,uploaded_by) VALUES($1,$2,$3,$4,'application/pdf',$5,$6,'fixture')", [ID.receiptDraft, ID.customer, ID.invoiceDraft, RECEIPT_BYTES, RECEIPT_BYTES.length, sha256('draft')])
  await q("INSERT INTO payment_methods(id,customer_id,provider,mode,provider_token,token_fingerprint,brand,last_four,exp_month,exp_year,status,is_default,consent_at,consent_text_version,source_attempt_id,created_by) VALUES($1,$2,'moyasar','live',$3,$4,'visa','4242',12,2030,'active',true,'2026-12-01T09:00:00Z','v1',$5,'fixture')",
    [ID.method, ID.customer, TOKEN_BOX, Buffer.alloc(32, 3), ID.attemptLive])
  const attempt = (id: string, invoiceId: string, order: string, provider: string, mode: string, kind: string, status: string, extra: Record<string, unknown> = {}) => q(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,provider_ref,amount_minor,currency,exponent,status,kind,provider_intent_ref,callback_secret,redirect_url,receipt_id,recorded_by,review_state,payment_method_id,succeeded_at,created_at)
    VALUES($1,$2,$3,$4,$5,$6,$7,'SAR',2,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,'2026-12-02T10:00:00.000001Z')`,
  [id, order, invoiceId, provider, mode, extra.provider_ref ?? null, extra.amount ?? 10350, status, kind, extra.intent ?? null, extra.secret ?? null, extra.redirect ?? null, extra.receipt ?? null, extra.recorded_by ?? null, extra.review ?? null, extra.method ?? null, extra.succeeded ?? null])
  await attempt(ID.attemptLive, ID.invoicePaid, ID.orderPaid, 'moyasar', 'live', 'form', 'succeeded', { provider_ref: 'pay_fixture_1', intent: INTENT_REF, secret: SECRETS.callbackSecret, redirect: `https://pay.example.test/checkout?s=${SECRETS.redirectToken}`, succeeded: '2026-12-02T10:30:00Z' })
  await attempt(ID.attemptSimulator, ID.invoicePaid, ID.orderPaid, 'simulator', 'simulator', 'hosted_invoice', 'failed', { amount: 500 })
  await attempt(ID.attemptTransfer, ID.invoiceOpen, ID.orderNoInvoice, 'bank_transfer', 'live', 'bank_transfer', 'pending', { amount: 2300, receipt: ID.receipt, recorded_by: 'account:1', review: 'pending' })
  await attempt(ID.attemptDraft, ID.invoiceDraft, ID.orderPaid, 'moyasar', 'test', 'hosted_invoice', 'created', { amount: 115 })
  await q("INSERT INTO bank_transfer_claims(invoice_id,value_date,sender_reference) VALUES($1,'2026-12-07','SENDER-REF-1')", [ID.invoiceOpen])
  const event = (id: string, attemptId: string | null, providerEvent: string, status: string, outcome: string) => q(`INSERT INTO payment_events(id,provider,provider_event_id,attempt_id,status,amount_minor,currency,exponent,verified,confirmed,outcome,received_at)
    VALUES($1,'moyasar',$2,$3,$4,10350,'SAR',2,true,true,$5,'2026-12-02T10:30:00.5Z')`, [id, providerEvent, attemptId, status, outcome])
  await event(ID.eventBound, ID.attemptLive, 'evt_1', 'succeeded', 'accepted'); await event(ID.eventUnbound, null, 'evt_2', 'failed', 'rejected'); await event(ID.eventDraft, ID.attemptDraft, 'evt_3', 'pending', 'accepted')
  await q("INSERT INTO renewals(id,subscription_id,period_start,period_end,kind,invoice_id,order_id,status) VALUES($1,$2,'2027-01-01','2027-01-31','renewal',NULL,NULL,'invoiced')", [randomUUID(), ID.subscription])
  await q("INSERT INTO ai_topups(id,customer_id,order_id,amount_minor,currency,usd_rate,units) VALUES($1,$2,$3,5000,'SAR',3.75,1000),($4,$2,$5,2000,'SAR',3.75,400)", [randomUUID(), ID.customer, ID.orderPaid, randomUUID(), ID.orderNoInvoice])
  await q("UPDATE ai_topups SET refunded_at='2026-12-09T00:00:00Z',refunded_by='fixture',refund_reason='fixture' WHERE amount_minor=2000")
  await q("INSERT INTO fulfillment_effects(id,order_id,job_id,operation_id,receipt,observed_digest,applied_at) VALUES($1,$2,$3,'op-1',$4,$5,now())", [randomUUID(), ID.orderPaid, randomUUID(), JSON.stringify({ note: SECRETS.hostReceipt }), 'a'.repeat(64)])
  await q("INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized) VALUES($1,$2,'billing',$3,$4,true)", [uuid(300), ID.tenant, ID.revision, JSON.stringify(snapshot.entitlement)])
  await q("INSERT INTO entitlement_state(control_tenant_id,applied_release_id,status) VALUES($1,$2,'active')", [ID.tenant, uuid(300)])
  // outbox: two kinds archived (one carrying an error text), one other kind, one sealed-token deletion
  await q("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status) VALUES($1,'reconcile.refund',$2,'d1',$3,'failed')", [ID.outboxRefund, ID.orderPaid, JSON.stringify({ order_id: ID.orderPaid, attempt_id: ID.attemptLive, automatic: true, error: SECRETS.outboxError })])
  await q("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status) VALUES($1,'payment.intervention',$2,'d2',$3,'done')", [ID.outboxIntervention, ID.orderPaid, JSON.stringify({ order_id: ID.orderPaid, attempt_id: ID.attemptLive, reason: 'duplicate', refunded: { currency: 'SAR', exponent: 2, minor: 100 } })])
  await q("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status) VALUES($1,'mail.send',$2,'d3',$3,'pending')", [ID.outboxOther, ID.orderPaid, JSON.stringify({ to: SECRETS.adminLogin })])
  await q("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status) VALUES($1,'payment_token.delete',$2,'d4',$3,'pending')", [ID.outboxToken, ID.method, JSON.stringify({ token: { box: Buffer.from('x'.repeat(48)).toString('base64') } })])
  // audit
  await q("INSERT INTO audit_events(id,actor,action,step,subject,reason,metadata,customer_id,changes,invoice_id,receipt_id) VALUES($1,'account:1','receipt.uploaded','receipt.uploaded',$2::text,'recorded','{}',$3,$4,$2::uuid,$5)",
    [ID.auditStep, ID.invoiceOpen, ID.customer, JSON.stringify({ size_bytes: { from: null, to: RECEIPT_BYTES.length } }), ID.receipt])
  await q("INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,'account:1','billing.settings_updated','billing_settings','fixture change',$2)", [ID.auditSettings,
    JSON.stringify({ before: { refund_window_days: 14, seller_email: 'old@seller.example' }, after: { refund_window_days: 30, seller_email: 'billing@seller.example' } })])
  await q("INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,'account:1','account.enrolled','account:9','fixture')", [ID.auditOther])
  await q("INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,'system','payment.intervention',$2,'fixture',$3)", [ID.auditMetadata, ID.orderPaid, JSON.stringify({ attempt_id: ID.attemptLive, operator_note: SECRETS.operatorNote })])
  // the rest of the process
  await q("INSERT INTO workspace_slugs(slug,customer_id,state) VALUES('fixture-co',$1,'active')", [ID.customer])
  await q("INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,stage) VALUES($1,$2,'issuer',1,$3,$4,$5,'host.example','fixture-co','db_fixture','active')", [randomUUID(), ID.tenant, 'f'.repeat(64), SECRETS.adminName, SECRETS.adminLogin])
  const request = uuid(400)
  await q("INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,code_hash,code_expires_at,plan) VALUES($1,$2,'requested','2026-12-10T00:00:00Z','account:1',$3,'2026-12-11T00:00:00Z',$4)", [request, ID.customer, Buffer.from(SECRETS.deletionCodeHash), JSON.stringify({ steps: [] })])
  await q('INSERT INTO tenant_deletion_steps(request_id,step,state,evidence) VALUES($1,\'preflight\',\'done\',$2)', [request, JSON.stringify({ note: SECRETS.evidence })])
  await q("SELECT setval('invoice_number_seq', 9, true)")
  await seedBillingSource(client)
}

/** The rows of a tenant the Liwan instance feeds (schema_100, schema_101): the snapshot with its secrets, the activations, the credits, the write-backs and the issues. */
async function seedBillingSource(client: Client) {
  const q = (sql: string, params: unknown[] = []) => client.query(sql, params)
  await q("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Fixture Source Tenant','saas','dedicated_managed','target-2',false)", [ID.sourceTenant])
  const entitlement = { modules: ['liwan_crm'], features: { 'crm.enabled': true }, digest: 'f'.repeat(64), compiler_version: '1' }
  await q("INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized,applied_at) VALUES($1,$2,'billing_source',$3,$4,true,'2026-12-22T10:00:00Z')", [ID.sourceRelease, ID.sourceTenant, ID.sourceRevision, JSON.stringify(entitlement)])
  await q("INSERT INTO entitlement_state(control_tenant_id,applied_release_id,status,source) VALUES($1,$2,'active','billing_source')", [ID.sourceTenant, ID.sourceRelease])
  await q("INSERT INTO entitlement_source_switches(id,control_tenant_id,from_source,to_source,actor,reason) VALUES($1,$2,'manual','billing_source','cli:fixture','move to the Liwan instance')", [ID.sourceSwitch, ID.sourceTenant])
  const snapshot = (id: number, status: string, contact: boolean) => ({ id, revision: 3, external_ref: `ref-${id}`, customer: { id: 7, external_ref: 'customer-7' },
    company_profile: { name: 'Fixture Source Co', legal_name: 'Fixture Source LLC', tax_number: '300000000000003', commercial_registration: '1010000001',
      address: contact ? { street: SECRETS.sourceStreet, city: 'Riyadh', postal_code: '11111', country_code: 'SA' } : null, phone: contact ? SECRETS.sourcePhone : null, email: contact ? SECRETS.sourceEmail : null, logo_url: contact ? SECRETS.sourceLogo : null },
    admin: { name: SECRETS.sourceAdminName, login: SECRETS.sourceAdminLogin }, lines: [{ product_code: 'APP-CRM', quantity: 1, free_until: null, options: ['crm.import'] }, { product_code: 'USERS', quantity: 5, free_until: '2027-01-31' }],
    cycle: 'yearly', status, founding_ends_on: null, renewal_date: '2027-12-01', covered_until: '2027-11-30', delivery_state: 'delivered', ...(contact ? { workspace_slug: 'fixture-source' } : {}),
    customer_portal_url: contact ? `https://billing.example.test/my/statement?access_token=${SECRETS.portalToken}` : null, updated_at: '2026-12-22T09:00:00.000Z' })
  // two- and one-digit ids: the archive orders them as numbers
  await q("INSERT INTO billing_source_subscriptions(subscription_id,revision,snapshot,origin,pull_seen_revision,control_tenant_id,bound_at,evaluated_at,delivery_attempts,delivery_attempts_key) VALUES(41,3,$1,'event',3,$2,'2026-12-22T09:00:00Z',now(),1,'3:fixture:digest')", [JSON.stringify(snapshot(41, 'active', true)), ID.sourceTenant])
  await q("INSERT INTO billing_source_subscriptions(subscription_id,revision,snapshot,origin,hold,held_since) VALUES(5,3,$1,'pull','unbound','2026-12-22T09:00:00Z')", [JSON.stringify(snapshot(5, 'founding', false))])
  // a founding on its way: the payload holds the customer's and the team's values, and neither it nor its digest is archived
  await q("INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,stage,founding,founding_sha256) VALUES($1,$2,'issuer',1,$3,$4,$5,'source.example','fixture-source','db_fixture_source','queued',$6,$7)",
    [randomUUID(), ID.sourceTenant, 'f'.repeat(64), SECRETS.sourceAdminName, SECRETS.sourceAdminLogin,
      JSON.stringify({ supportAccount: { name: 'Team', login: SECRETS.foundingTeamLogin }, profile: { phone: SECRETS.foundingPhone } }), SECRETS.foundingSha256])
  await q("INSERT INTO billing_source_activations(id,subscription_id,kind,actor,reason,revision) VALUES($1,41,'automatic','billing_source','source_status_active',3)", [ID.activationAutomatic])
  await q("INSERT INTO billing_source_activations(id,subscription_id,kind,actor,reason,valid_until,ended_at,end_cause,ended_by) VALUES($1,41,'manual','cli:fixture','customer paid by transfer','2026-12-31','2026-12-23T00:00:00Z','superseded','billing_source')", [ID.activationManual])
  await q(`INSERT INTO billing_source_pack_credits(invoice_id,line_no,customer_ref,product_code,quantity,state,cause,kind,amount,control_tenant_id,credited_at) VALUES
    (7781,0,'customer-7','PACK-AI',2,'credited',NULL,'ai',9007199254740993,$1,'2026-12-22T11:00:00Z'), (7781,1,'customer-7','PACK-STORAGE',1,'credited',NULL,'storage',10240,$1,'2026-12-22T11:00:00Z'),
    (900,0,'customer-9','PACK-AI',1,'held','customer_unknown','ai',NULL,NULL,NULL), (900,1,'customer-9','PACK-NEW',1.5,'unmapped',NULL,NULL,NULL,NULL,NULL)`, [ID.sourceTenant])
  await q("INSERT INTO billing_source_writebacks(subscription_id,kind,body,reported_at,acknowledged_at) VALUES(41,'delivery',$1,'2026-12-22T10:00:00Z','2026-12-22T10:00:00Z'),(41,'usage',$2,now(),NULL)",
    [JSON.stringify({ state: 'delivered', workspace_url: `https://${SECRETS.workspaceHost}` }), JSON.stringify({ lines: [{ product_code: 'USERS', used: 3, limit: 5 }] })])
  await q("INSERT INTO billing_source_issues(id,kind,subject,detail) VALUES($1,'delivery_failed','subscription:41',$2)", [ID.sourceIssue, JSON.stringify({ code: 'tenant_unreachable' })])
  await q("INSERT INTO billing_source_issues(id,kind,subject,detail,resolved_at) VALUES($1,'event_gap','sequence:206-208',$2,now())", [ID.sourceIssueResolved, JSON.stringify({ from: '206', to: '208' })])
  await q("INSERT INTO billing_source_issues(id,kind,subject,detail) VALUES($1,'subscription_held','subscription:5',$2)",
    [ID.sourceIssueModule, JSON.stringify({ hold: 'compile_refused', code: 'module_requirement_missing', app: 'people', feature: 'fieldwork.routes', needs: 'fieldwork.maps' })])
  await q("INSERT INTO billing_source_issues(id,kind,subject,detail) VALUES($1,'founding_changed','subscription:41',$2)", [ID.sourceIssueChanged, JSON.stringify({ fields: ['admin.login'] })])
  const audit = (id: string, action: string, subject: string, metadata: unknown) => q("INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,'cli:fixture',$2,$3,'fixture',$4)", [id, action, subject, JSON.stringify(metadata)])
  await audit(ID.auditGrant, 'entitlement.manual_granted', ID.sourceTenant, { apps: ['crm'], digest: 'f'.repeat(64), replaced: 'billing', release_id: ID.sourceRelease, lifted_non_payment: true, ended_trial_ends_at: '2026-12-30T09:00:00.000Z' })
  await audit(ID.auditAdopted, 'tenant.billing_source_adopted', ID.sourceTenant, { subscription_id: '41', from_source: 'manual' })
  await audit(ID.auditSuspended, 'tenant.vendor_suspended', ID.sourceTenant, { source: 'billing_source' })
  await audit(ID.auditActivated, 'subscription.billing_source_activated', '41', { valid_until: '2026-12-31' })
}

/** Creates the scratch database, migrates it, seeds it and makes a read-only role with exactly the grants the `grants` command prints. */
export async function createFixtureDb(label: string): Promise<FixtureDb> {
  const name = `liwan_control_scratch_arch${label}${randomUUID().slice(0, 8).replace(/-/g, '')}`
  const admin = new Pool({ connectionString: withDb('postgres') })
  try { await admin.query(`CREATE DATABASE ${name}`) } finally { await admin.end() }
  const dbUrl = withDb(name)
  const pool = new Pool({ connectionString: dbUrl })
  process.env.CONTROL_ALLOW_EMPTY_DATABASE = '1'
  await migrate(pool)
  const client = new Client({ connectionString: dbUrl })
  await client.connect()
  try { await seed(client) } finally { await client.end() }

  const reader = `liwan_archive_reader_${randomUUID().slice(0, 8).replace(/-/g, '')}`
  await pool.query(`CREATE ROLE ${reader} LOGIN PASSWORD 'scratch-password'`)
  await pool.query(`GRANT CONNECT ON DATABASE ${name} TO ${reader}`)
  for (const statement of grantStatements(reader)) await pool.query(statement)
  const readerUrl = new URL(dbUrl)
  readerUrl.username = reader; readerUrl.password = 'scratch-password'
  const cleanup = async () => {
    await pool.query(`DROP OWNED BY ${reader}`).catch(() => undefined)
    await pool.query(`DROP ROLE IF EXISTS ${reader}`).catch(() => undefined)
    await pool.end()
    const closer = new Pool({ connectionString: withDb('postgres') })
    try { await closer.query(`DROP DATABASE IF EXISTS ${name} WITH (FORCE)`) } finally { await closer.end() }
  }
  return { name, url: dbUrl, pool, readerUrl: readerUrl.toString(), reader, cleanup }
}
