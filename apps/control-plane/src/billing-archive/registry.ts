// The registry of the D4a billing archive: which tables are archived, which columns of them are emitted, which are
// withheld and why, and which key paths each JSON column may carry. Everything the export reads comes from here; the
// coverage proof in snapshot.ts compares it with the real catalog on every run, so a new table or column that nobody
// declared stops the export instead of being left out (or put in) silently.
//
// This file imports nothing from src/commercial, config or db: those pull the payment-token key ring and a pool with a
// 30 second statement timeout, and the archive tool needs neither.

export const TOOL_VERSION = '1'
export const ARCHIVE_FORMAT = 'liwan-billing-archive/1'
/** The newest migration this registry was written against. A database on another version aborts the run. */
export const SCHEMA_VERSION = 116

/** Why a row is left out of an archive table. A row matching none of its table's exclusions is archived. */
export type Exclusion = { reason: string; where: string; listIds?: boolean }

/** A tree of the keys a JSON column may carry. `true` accepts any value; arrays are transparent; `'*'` matches any key (a map). */
export type Tree = true | { [key: string]: Tree }
export type JsonPolicy = { tree: Tree }

export type ColType = 'uuid' | 'text' | 'int' | 'bigint' | 'numeric' | 'bool' | 'date' | 'ts' | 'json' | 'intarray'
/** Postgres types (as format_type prints them) each column type may sit on. `bytea` is on no list: the serializer never takes it. */
export const PG_TYPES: Record<ColType, RegExp> = {
  uuid: /^uuid$/, text: /^text$/, int: /^(integer|smallint)$/, bigint: /^bigint$/, numeric: /^numeric(\(\d+,\d+\))?$/, bool: /^boolean$/,
  date: /^date$/, ts: /^timestamp with time zone$/, json: /^jsonb$/, intarray: /^integer\[\]$/,
}

export type Col = {
  name: string; type: ColType; json?: JsonPolicy
  /** A derived column: the SQL expression (over the table's own columns) that produces its text. */
  sql?: string
  /** What the derived column reads, as table.column pairs the role needs SELECT on. */
  needs?: [table: string, column: string][]
}
export type Withheld = { column: string; reason: string }
/**
 * A reference the closure check follows: every non-NULL value of `column` must be a key of one of `to`, or an excluded row, or it is an anomaly.
 * `when` limits it to the rows whose column holds that value: elsewhere `column` names something the archive has no table for.
 */
export type Ref = { column: string; to: string[]; when?: { column: string; value: string } }

export type TableSpec = {
  name: string
  tier: 'A' | 'B'
  /** `sequence`: a Postgres sequence, archived as its one state row. */
  kind?: 'sequence'
  key: string[]
  columns: Col[]
  /** Columns the file carries that the database does not produce (the receipt file name). */
  extra?: string[]
  withheld: Withheld[]
  exclusions?: Exclusion[]
  refs?: Ref[]
  note?: string
}

// ---------------------------------------------------------------------------------------------------------------------
// JSON key trees

const MONEY: Tree = { currency: true, exponent: true, minor: true }
const CADENCE: Tree = { unit: true, count: true }
const PRICE: Tree = { cadence: CADENCE, amount: MONEY }
const MAP: Tree = { '*': true }
const AUDIENCE: Tree = { kind: true, customer_id: true }
// The invoice's seller block is the vendor's own legal identity, printed on the invoice: its email and phone are
// invoice content, so they are named here and so allowed past the personal-key deny list.
const SELLER: Tree = { legal_name_ar: true, legal_name_en: true, commercial_registration: true, address: true, city: true, country: true, email: true, phone: true }
const ENTITLEMENT: Tree = { catalog_release_id: true, modules: true, features: MAP, compiler_version: true, digest: true }
const PRICING: Tree = {
  plan_revision_id: true, bundle_revision_ids: true, paid_extra_branches: true, base_minor: true, paid_users: true, paid_storage_gb: true,
  bundle_minor: true, branch_unit_minor: true, user_unit_minor: true, storage_unit_minor: true,
}
const SNAPSHOT: Tree = {
  customer_id: true, tenant_id: true, plan_revision_id: true, bundle_revision_ids: true, terms_revision_id: true, policy_revision_id: true,
  cadence: CADENCE, term_start: true, term_end: true, period_start: true, period_end: true, included_extra_branches: true, extra_branch_count: true,
  entitlement: ENTITLEMENT, quote_id: true, trial_end: true, pricing: PRICING, branch_archive_ids: true, branch_restore_ids: true,
}
const QUOTE_LINE: Tree = {
  key: true, kind: true, timing: true, description: true, quantity: true, amount: MONEY, period_start: true, period_end: true,
  source_revision_id: true, ai_topup: { units: true, usd_rate: true },
}
const QUOTE: Tree = {
  id: true, customer_id: true, subscription_id: true, expected_subscription_revision: true, plan_revision_id: true, bundle_revision_ids: true,
  terms_revision_id: true, entitlement_digest: true, requested_extra_branches: true, requested_users: true, requested_storage_mb: true,
  cadence: CADENCE, effective_date: true, policy_revision_id: true, lines: QUOTE_LINE, due_now: MONEY, next_renewal: MONEY, next_renewal_at: true,
  expires_at: true, digest: true,
}
const TERMS: Tree = {
  id: true, customer_id: true, reason: true, base_price: PRICE, bundle_prices: { '*': PRICE }, included_extra_branches: true, extra_branch_price: PRICE,
  extra_branches_limit: true, limits: MAP, term_months: true, cadence: CADENCE,
}
const PAID_THROUGH: Tree = { '*': { quantity: true, through: true } }
const KEPT_LEDGER: Tree = {
  kept: { bundle_revision_ids: true, paid_users: true, paid_storage_gb: true, paid_extra_branches: true }, paid_through: PAID_THROUGH, order_ids: true,
}
const CATALOG_FEATURE: Tree = { key: true, kind: true, selectable: true, requires: true, enforcement_refs: true, parent: true, ceiling: true }
const CATALOG_APPLICATION: Tree = {
  id: true, name_ar: true, name_en: true, modules: true, requires_apps: true, conflicts_with_apps: true, selectable: true, sellable: true, features: CATALOG_FEATURE,
}
/** The facts a process step may carry (packages/commercial-contracts audit.ts, processChangeFieldSchema): each is a from/to pair. */
const CHANGE_FIELDS = ['amount_minor', 'size_bytes', 'value_date', 'due_at', 'payment_state', 'invoice_status', 'subscription_state', 'review_state',
  'order_id', 'attempt_id', 'credit_note_id', 'replacement_order_id', 'replacement_invoice_id']
const CHANGES: Tree = Object.fromEntries(CHANGE_FIELDS.map(field => [field, { from: true, to: true }]))
/** The keys of a reconcile.refund or payment.intervention payload once `error` and `token` are removed in SQL and `had_error` added. */
const OUTBOX_PAYLOAD: Tree = {
  order_id: true, attempt_id: true, payment_id: true, event_id: true, duplicate: true, automatic: true, reference: true, adjustment_id: true,
  requested_by: true, reason: true, refunded: MONEY, had_error: true,
}
/** A Liwan subscription snapshot (events/catalogue.ts subscriptionSnapshotSchema) once SOURCE_SNAPSHOT_WITHHELD is removed in SQL: who is billed for what, and until when. */
const SOURCE_SNAPSHOT: Tree = {
  id: true, revision: true, external_ref: true, customer: { id: true, external_ref: true },
  company_profile: { name: true, legal_name: true, tax_number: true, commercial_registration: true },
  lines: { product_code: true, quantity: true, free_until: true, options: true, limits: true }, cycle: true, status: true, founding_ends_on: true, renewal_date: true, covered_until: true,
  delivery_state: true, workspace_slug: true, updated_at: true,
}
/** The detail of a billing-source issue (billing-source/issues.ts): codes, counts, dates, names of changed fields and fixed error classes, so `code`, `error` and `to` are named here past the deny list. */
const ISSUE_DETAIL: Tree = Object.fromEntries(['app', 'attempts', 'cause', 'code', 'count', 'error', 'failures', 'feature', 'fields', 'from', 'hold', 'needs', 'product_code', 'pulled', 'releases', 'revision',
  'since', 'stored', 'subscription', 'to', 'valid_until', 'writeback'].map(key => [key, true]))
const BILLING_SETTINGS_VIEW = ['refund_window_days', 'onboarding_fee_minor', 'onboarding_currency', 'onboarding_exponent', 'bank_account_name', 'bank_account_number',
  'bank_iban', 'bank_instructions_ar', 'bank_instructions_en', 'seller_legal_name_ar', 'seller_legal_name_en', 'seller_commercial_registration', 'seller_address',
  'seller_city', 'seller_country', 'seller_email', 'seller_phone', 'transfer_activation']
const AI_SETTINGS_VIEW = ['topup_amounts_minor', 'topup_minimum_minor', 'usd_rate', 'trial_allowance_minor', 'monthly_allowance_minor']
const SETTINGS_BEFORE_AFTER: Tree = Object.fromEntries([...BILLING_SETTINGS_VIEW, ...AI_SETTINGS_VIEW].map(key => [key, true]))

/** Keys of `audit_events.metadata` the archive keeps (ids, amounts and states). Every other key is dropped and counted in manifest.redactions. */
export const AUDIT_METADATA_KEYS = ['attempt_id', 'event_id', 'refunded_minor', 'order_id', 'invoice_id', 'receipt_id', 'subscription_id', 'customer_id', 'adjustment_id',
  'amount_minor', 'currency', 'exponent', 'provider', 'mode', 'status', 'outcome', 'kind', 'cause', 'reason_code', 'payment_method_id', 'terms_revision_id',
  'plan_revision_id', 'quote_id', 'release_id', 'payment_id', 'provider_ref', 'void_invoice_ids', 'consent_text_version', 'target_revision_id',
  'source', 'from_source', 'replaced', 'apps', 'digest', 'valid_until', 'lifted_non_payment', 'ended_trial_ends_at']
/** The two actions whose metadata is the whole before/after of a settings row. */
const SETTINGS_ACTIONS = ['billing.settings_updated', 'ai_billing.settings_updated']
const sqlList = (values: string[]): string => values.map(value => `'${value.replace(/'/g, "''")}'`).join(', ')
/** These exact audit subjects name host jobs, not billing records. Their actor and reason keep the usual audit policy. */
const FOUNDING_JOB_ACTIONS = ['subscription.billing_source_founding_retry_requested', 'subscription.billing_source_founding_retry_stopped',
  'subscription.billing_source_founding_retry_approved', 'subscription.billing_source_founding_retry_refused', 'billing_source.founding_confirmation_reconciled']
const FOUNDING_JOB_SUBJECT_WHERE = `action IN (${sqlList(FOUNDING_JOB_ACTIONS)})`
export const AUDIT_JOB_SUBJECT_DROPPED_SQL = `SELECT count(*)::text AS count FROM audit_events WHERE %WHERE% AND ${FOUNDING_JOB_SUBJECT_WHERE} AND subject IS NOT NULL`
/** The metadata an archived audit row keeps, built in SQL so the dropped keys never leave the database. */
const AUDIT_METADATA_SQL = `(SELECT coalesce(jsonb_object_agg(e.key, e.value), '{}'::jsonb) FROM jsonb_each(metadata) e
  WHERE e.key IN (${sqlList(AUDIT_METADATA_KEYS)}) OR (action IN (${sqlList(SETTINGS_ACTIONS)}) AND e.key IN ('before', 'after')))::text`
/** The dropped metadata keys of the archived rows, for manifest.redactions. */
export const AUDIT_METADATA_DROPPED_SQL = `SELECT e.key AS key, count(*)::text AS count FROM audit_events, jsonb_each(metadata) e WHERE %WHERE%
  AND NOT (e.key IN (${sqlList(AUDIT_METADATA_KEYS)}) OR (action IN (${sqlList(SETTINGS_ACTIONS)}) AND e.key IN ('before', 'after'))) GROUP BY e.key ORDER BY e.key COLLATE "C"`
const AUDIT_METADATA: Tree = { ...Object.fromEntries(AUDIT_METADATA_KEYS.map(key => [key, true])), before: SETTINGS_BEFORE_AFTER, after: SETTINGS_BEFORE_AFTER }

/**
 * Keys denied in every JSON column unless the column's tree names the key itself: `client_address` and the personal keys of
 * a closed deletion record (commercial/tenant-deletion-run.ts PERSONAL_KEYS), which name a recipient, a person or a secret code.
 */
export const DENIED_KEYS = new Set(['client_address', 'to', 'email', 'recipient', 'admin_login', 'previous_admin_login', 'previous', 'current', 'admin_name', 'login',
  'mobile', 'phone', 'code', 'token', 'address_hash', 'error', 'operator_reason'])

// ---------------------------------------------------------------------------------------------------------------------
// Audit action families

/** The families of audit action that belong to billing. An action in a family that the list below does not know aborts the run. */
export const BILLING_ACTION_PREFIXES = ['payment.', 'payment_method.', 'payment_token.', 'invoice.', 'invoices.', 'transfer.', 'receipt.', 'order.', 'ai_topup.', 'ai_billing.',
  'billing.', 'customer_terms.', 'subscription.', 'trial.', 'auto_renew.', 'free_base_lock.', 'plan.', 'bundle.',
  'entitlement.', 'tenant.billing_source_', 'tenant.vendor_', 'billing_source.founding_confirmation_']
/** Every billing action the control plane writes (packages/commercial-contracts audit.ts AUDIT_ACTIONS, the billing families). A test keeps the two lists equal. */
export const BILLING_ACTIONS = [
  'ai_billing.settings_updated', 'ai_topup.refunded', 'auto_renew.disabled', 'auto_renew.enabled', 'auto_renew.not_enabled', 'billing.settings_updated', 'customer_terms.created',
  ...FOUNDING_JOB_ACTIONS,
  'bundle.created', 'bundle.deleted', 'bundle.edit', 'bundle.publish', 'bundle.restore', 'bundle.revision_created', 'bundle.validate', 'bundle.withdraw',
  'plan.created', 'plan.deleted', 'plan.edit', 'plan.publish', 'plan.restore', 'plan.revision_created', 'plan.validate', 'plan.withdraw', 'plan.withdrawn_by_publish',
  'entitlement.manual_granted', 'free_base_lock.failed', 'invoice.credit_pending', 'invoice.credit_refunded', 'invoice.refund_requested', 'invoice.replaced', 'invoice.voided', 'invoices.exported',
  'order.accepted', 'order.cancelled',
  'payment.bank_transfer_duplicate', 'payment.bank_transfer_received', 'payment.card_not_saved', 'payment.direct_payment_missing', 'payment.duplicate_charge', 'payment.duplicate_refunded',
  'payment.form_attempt_closed', 'payment.form_attempt_needs_review', 'payment.form_declined', 'payment.form_hint_rejected', 'payment.form_payment_refunded', 'payment.form_payment_rejected',
  'payment.form_payment_searched', 'payment.form_rejection_suppressed', 'payment.form_search_rejected', 'payment.form_settled', 'payment.intervention', 'payment.refund_duplicate_closed',
  'payment.refund_hold_released', 'payment.refund_rechecked', 'payment.refund_rejected', 'payment.saved_card_charge_refused', 'payment.saved_card_declined',
  'payment.saved_card_needs_customer_action', 'payment.saved_card_unusable', 'payment.token_orphan_deleted', 'payment.webhook_verification',
  'payment_method.removed', 'payment_method.saved', 'payment_token.delete_adapter_unavailable',
  'receipt.uploaded', 'subscription.billing_source_activated', 'subscription.billing_source_deactivated', 'subscription.billing_source_founding_mode_changed', 'subscription.cancel_requested', 'subscription.cancel_withdrawn', 'subscription.cancellation_effective', 'subscription.refund_lock_armed',
  'subscription.resumed', 'subscription.suspended',
  'tenant.billing_source_adopted', 'tenant.billing_source_founding_reserved', 'tenant.vendor_resumed', 'tenant.vendor_suspended',
  'transfer.approved', 'transfer.recorded', 'transfer.rejected',
  'trial.conversion_reverted', 'trial.converted', 'trial.ended', 'trial.expiry_push_failed', 'trial.extended', 'trial.lapsed', 'trial.policy_bootstrap_queued', 'trial.reopened', 'trial.started',
]

// ---------------------------------------------------------------------------------------------------------------------
// Tables

const DRAFT_INVOICES = "SELECT id FROM invoices WHERE status = 'draft'"
const underDraft = (column: string): Exclusion => ({ reason: 'draft_invoice', where: `${column} IN (${DRAFT_INVOICES})`, listIds: true })

/** `name:type` pairs, space separated. */
function cols(spec: string): Col[] {
  return spec.trim().split(/\s+/).map(pair => { const [name, type] = pair.split(':'); return { name: name!, type: type as ColType } })
}
const json = (name: string, tree: Tree): Col => ({ name, type: 'json', json: { tree } })
const withheld = (reason: string, ...columns: string[]): Withheld[] => columns.map(column => ({ column, reason }))

const SELLER_FROM_SETTINGS = `(SELECT jsonb_build_object('legal_name_ar', seller_legal_name_ar, 'legal_name_en', seller_legal_name_en, 'commercial_registration', seller_commercial_registration,
  'address', seller_address, 'city', seller_city, 'country', seller_country, 'email', seller_email, 'phone', seller_phone)
  FROM billing_settings WHERE singleton AND (seller_legal_name_ar <> '' OR seller_legal_name_en <> ''))`
const SELLER_NEEDS: [string, string][] = ['seller_legal_name_ar', 'seller_legal_name_en', 'seller_commercial_registration', 'seller_address', 'seller_city', 'seller_country', 'seller_email',
  'seller_phone', 'singleton'].map(column => ['billing_settings', column])

const CREDENTIAL = 'a credential or a provider secret: it is never archived'
const INFRA = 'infrastructure state of the tenant, not a billing record'
const OPERATIONAL = 'operational bookkeeping of a worker, not a billing record'
const PERSONAL = 'names a person; the archive keeps no personal contact data'

/** The keys of a stored Liwan snapshot that never leave the database: the portal link carries the customer's portal token. */
const SOURCE_SNAPSHOT_WITHHELD: Withheld[] = [
  { column: 'snapshot.customer_portal_url', reason: 'a link that carries the customer\'s portal token: a credential, never archived' },
  { column: 'snapshot.admin', reason: PERSONAL },
  ...withheld('contact data of the customer; the archive keeps the legal identity only', 'snapshot.company_profile.address', 'snapshot.company_profile.phone', 'snapshot.company_profile.email',
    'snapshot.company_profile.logo_url'),
]
/** The SQL of a JSON column without its withheld paths (`<column>.<key>.<key>`). */
const stripped = (column: string, paths: Withheld[]): string => `(${[column, ...paths.map(w => `'{${w.column.split('.').slice(1).join(',')}}'`)].join(' #- ')})::text`
const WRITEBACK_WITHHELD = withheld(INFRA, 'body.workspace_url')

export const TABLES: TableSpec[] = [
  // Tier A: the financial record
  { name: 'invoices', tier: 'A', key: ['id'],
    columns: [...cols('id:uuid number:text customer_id:uuid subscription_id:uuid order_id:uuid kind:text status:text currency:text exponent:int subtotal_minor:bigint tax_minor:bigint total_minor:bigint period_start:date period_end:date issued_at:ts due_at:ts paid_at:ts created_at:ts'),
      json('seller', SELLER),
      { name: 'seller_resolved', type: 'json', json: { tree: SELLER }, sql: `coalesce(seller, ${SELLER_FROM_SETTINGS})::text`, needs: SELLER_NEEDS },
      { name: 'seller_source', type: 'text', sql: `CASE WHEN seller IS NOT NULL THEN 'invoice' WHEN ${SELLER_FROM_SETTINGS} IS NOT NULL THEN 'billing_settings_at_export' ELSE 'none' END`, needs: SELLER_NEEDS }],
    withheld: [], exclusions: [{ reason: 'draft_invoice', where: "status = 'draft'", listIds: true }],
    refs: [{ column: 'customer_id', to: ['customers.id'] }, { column: 'subscription_id', to: ['subscriptions.id'] }, { column: 'order_id', to: ['orders.id'] }] },
  { name: 'invoice_lines', tier: 'A', key: ['id'],
    columns: cols('id:uuid invoice_id:uuid position:int key:text kind:text timing:text description:text quantity:int unit_minor:bigint amount_minor:bigint currency:text exponent:int period_start:date period_end:date source_revision_id:uuid free_quantity:int'),
    withheld: [], exclusions: [underDraft('invoice_id')],
    refs: [{ column: 'invoice_id', to: ['invoices.id'] }, { column: 'source_revision_id', to: ['plan_revisions.id', 'bundle_revisions.id', 'pricing_policy_revisions.id'] }] },
  { name: 'invoice_adjustments', tier: 'A', key: ['id'],
    columns: cols('id:uuid invoice_id:uuid customer_id:uuid kind:text reason:text amount_minor:bigint currency:text exponent:int status:text created_by:text created_at:ts refund_reference:text refunded_by:text refunded_at:ts origin:text cause:text'),
    withheld: [], exclusions: [underDraft('invoice_id')],
    refs: [{ column: 'invoice_id', to: ['invoices.id'] }, { column: 'customer_id', to: ['customers.id'] }] },
  { name: 'invoice_due_extensions', tier: 'A', key: ['invoice_id'],
    columns: cols('invoice_id:uuid due_at:ts created_by:text created_at:ts'),
    withheld: [], exclusions: [underDraft('invoice_id')], refs: [{ column: 'invoice_id', to: ['invoices.id'] }] },
  { name: 'payment_attempts', tier: 'A', key: ['id'],
    columns: cols(`id:uuid order_id:uuid invoice_id:uuid provider:text mode:text provider_ref:text provider_intent_ref:text merchant_ref:text amount_minor:bigint currency:text exponent:int status:text created_at:ts updated_at:ts
      value_date:date succeeded_at:ts kind:text save_card:bool consent_at:ts consent_text_version:text declined_payment_ref:text opened_by:text payment_method_id:uuid charge_sent_at:ts
      payment_hold_until:ts receipt_id:uuid recorded_by:text review_state:text reviewed_by:text reviewed_at:ts review_reason:text trial_ends_at:ts`),
    // provider_intent_ref is the provider's payment-intent id (schema_061), the only provider link of a form attempt. Reading or cancelling an intent
    // takes the vendor's secret key and paying one takes its client_secret (never stored here), so the id alone pays nothing: it is archived.
    withheld: [...withheld(CREDENTIAL, 'callback_secret'), { column: 'redirect_url', reason: 'a provider checkout link that carries the payer session: it is never archived' }],
    exclusions: [underDraft('invoice_id')],
    refs: [{ column: 'order_id', to: ['orders.id'] }, { column: 'invoice_id', to: ['invoices.id'] }, { column: 'payment_method_id', to: ['payment_methods.id'] }, { column: 'receipt_id', to: ['payment_receipts.id'] }] },
  { name: 'payment_events', tier: 'A', key: ['id'],
    columns: cols('id:uuid provider:text provider_event_id:text attempt_id:uuid status:text amount_minor:bigint currency:text exponent:int verified:bool confirmed:bool outcome:text reason:text received_at:ts'),
    withheld: [], exclusions: [{ reason: 'draft_invoice', where: `attempt_id IN (SELECT id FROM payment_attempts WHERE invoice_id IN (${DRAFT_INVOICES}))`, listIds: true }],
    refs: [{ column: 'attempt_id', to: ['payment_attempts.id'] }] },
  { name: 'payment_methods', tier: 'A', key: ['id'],
    columns: cols('id:uuid customer_id:uuid provider:text mode:text brand:text last_four:text funding:text status:text is_default:bool consent_at:ts consent_text_version:text source_attempt_id:uuid created_by:text created_at:ts removed_at:ts removed_by:text'),
    withheld: [{ column: 'provider_token', reason: 'the sealed card token: it is never read or archived, not even its presence' },
      { column: 'token_fingerprint', reason: 'a keyed digest of the card token: it identifies the token and is never archived' },
      { column: 'exp_month', reason: 'card expiry is card data the archive does not keep' }, { column: 'exp_year', reason: 'card expiry is card data the archive does not keep' }],
    refs: [{ column: 'customer_id', to: ['customers.id'] }, { column: 'source_attempt_id', to: ['payment_attempts.id'] }] },
  { name: 'payment_receipts', tier: 'A', key: ['id'],
    columns: cols('id:uuid customer_id:uuid invoice_id:uuid media_type:text size_bytes:int sha256:text uploaded_by:text created_at:ts content_deleted_at:ts'),
    extra: ['file'],
    withheld: [{ column: 'content', reason: 'the uploaded file: written to receipts/<id>.<ext> and checked against sha256, never into a data file' }],
    exclusions: [underDraft('invoice_id')],
    refs: [{ column: 'customer_id', to: ['customers.id'] }, { column: 'invoice_id', to: ['invoices.id'] }] },
  { name: 'bank_transfer_claims', tier: 'A', key: ['invoice_id'],
    columns: cols('invoice_id:uuid value_date:date sender_reference:text claimed_at:ts updated_at:ts receipt_id:uuid recorded_by:text recorded_reference:text recorded_value_date:date recorded_at:ts'),
    withheld: [], exclusions: [underDraft('invoice_id')],
    refs: [{ column: 'invoice_id', to: ['invoices.id'] }, { column: 'receipt_id', to: ['payment_receipts.id'] }] },
  { name: 'orders', tier: 'A', key: ['id'],
    columns: cols(`id:uuid customer_id:uuid subscription_id:uuid kind:text quote_id:uuid target_revision_id:uuid expected_applied_revision_id:uuid payment_state:text fulfillment_state:text cancelled:bool
      effective_at:ts idempotency_key:text request_digest:text due_now_minor:bigint currency:text exponent:int created_at:ts paid_attempt_id:uuid fulfillment_retries:int automatic_refund:bool
      fulfillment_retry_at:ts fulfillment_failure_code:text replaces_order_id:uuid`),
    withheld: [],
    refs: [{ column: 'customer_id', to: ['customers.id'] }, { column: 'subscription_id', to: ['subscriptions.id'] }, { column: 'quote_id', to: ['commercial_quotes.id'] },
      { column: 'target_revision_id', to: ['subscription_revisions.id'] }, { column: 'expected_applied_revision_id', to: ['subscription_revisions.id'] },
      { column: 'paid_attempt_id', to: ['payment_attempts.id'] }, { column: 'replaces_order_id', to: ['orders.id'] }] },
  { name: 'customers', tier: 'A', key: ['id'],
    columns: cols('id:uuid name:text tenant_id:uuid created_at:ts commercial_setup_required:bool trial_used_at:ts'),
    withheld: [...withheld(PERSONAL, 'admin_name', 'admin_login'), ...withheld(OPERATIONAL, 'enrollment_request_id', 'creation_request_id', 'creation_digest')],
    refs: [{ column: 'tenant_id', to: ['tenants.id'] }] },
  { name: 'tenants', tier: 'A', key: ['id'],
    columns: cols('id:uuid name:text commercial_mode:text hosting_model:text status:text created_at:ts'),
    withheld: withheld(INFRA, 'inventory_target', 'catalog_version', 'catalog_tier', 'desired_policy', 'observed_policy', 'policy_revision', 'health_checked_at', 'operations_enabled',
      'commercial_expiry_supported', 'post_trial_supported', 'excess_supported') },
  { name: 'billing_settings', tier: 'A', key: ['singleton'],
    columns: cols(`singleton:bool refund_window_days:int onboarding_fee_minor:bigint onboarding_currency:text onboarding_exponent:int bank_account_name:text bank_account_number:text bank_iban:text
      bank_instructions_ar:text bank_instructions_en:text updated_by:text updated_at:ts seller_legal_name_ar:text seller_legal_name_en:text seller_commercial_registration:text seller_address:text
      seller_city:text seller_country:text seller_email:text seller_phone:text transfer_activation:text`),
    withheld: [], note: 'The vendor\'s own invoicing identity and bank account, printed on every invoice.' },

  // Tier B: what the money record points at, and the process around it
  { name: 'subscriptions', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid customer_id:uuid tenant_id:uuid state:text revision:int applied_revision_id:uuid target_revision_id:uuid renewal_at:date auto_renew_enabled:bool auto_renew_consent_at:ts trial_ends_at:ts grace_ends_at:ts created_at:ts manual_suspension:bool billing_blocked_at:ts renewal_failure:text renewal_failed_at:ts suspended_from:text trial_outcome:text'),
      json('trial_paid_through', PAID_THROUGH), ...cols('trial_ended_at:ts cancel_requested_at:ts cancel_requested_by:text cancel_reason:text left_service_at:ts')],
    withheld: [], refs: [{ column: 'customer_id', to: ['customers.id'] }, { column: 'tenant_id', to: ['tenants.id'] },
      { column: 'applied_revision_id', to: ['subscription_revisions.id'] }, { column: 'target_revision_id', to: ['subscription_revisions.id'] }] },
  { name: 'subscription_revisions', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid subscription_id:uuid revision:int'), json('snapshot', SNAPSHOT), ...cols('quote_id:uuid created_at:ts')],
    withheld: [], refs: [{ column: 'subscription_id', to: ['subscriptions.id'] }, { column: 'quote_id', to: ['commercial_quotes.id'] }] },
  { name: 'commercial_quotes', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid customer_id:text'), json('payload', QUOTE), ...cols('digest:text expires_at:ts created_at:ts')],
    withheld: [], refs: [{ column: 'customer_id', to: ['customers.id'] }] },
  { name: 'renewals', tier: 'B', key: ['id'],
    columns: cols('id:uuid subscription_id:uuid period_start:date period_end:date kind:text invoice_id:uuid order_id:uuid status:text created_at:ts'),
    withheld: [], exclusions: [underDraft('invoice_id')],
    refs: [{ column: 'subscription_id', to: ['subscriptions.id'] }, { column: 'invoice_id', to: ['invoices.id'] }, { column: 'order_id', to: ['orders.id'] }] },
  { name: 'ai_topups', tier: 'B', key: ['id'],
    columns: cols('id:uuid customer_id:uuid order_id:uuid amount_minor:bigint currency:text usd_rate:numeric units:bigint created_at:ts refunded_at:ts refunded_by:text refund_reason:text'),
    withheld: [], refs: [{ column: 'customer_id', to: ['customers.id'] }, { column: 'order_id', to: ['orders.id'] }] },
  { name: 'free_base_locks', tier: 'B', key: ['subscription_id'],
    columns: [...cols('subscription_id:uuid pre_lock_revision_id:uuid period_start:date armed_at:ts trial_ended_at:ts'), json('kept', KEPT_LEDGER),
      ...cols('customer_retry_at:ts state:text order_id:uuid attempts:int order_seq:int next_attempt_at:ts reason:text cause:text excluded_until:ts')],
    withheld: [], refs: [{ column: 'subscription_id', to: ['subscriptions.id'] }, { column: 'pre_lock_revision_id', to: ['subscription_revisions.id'] }, { column: 'order_id', to: ['orders.id'] }] },
  { name: 'customer_terms_revisions', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid customer_id:uuid'), json('payload', TERMS), ...cols('reason:text created_by:text created_at:ts')],
    withheld: [], refs: [{ column: 'customer_id', to: ['customers.id'] }] },
  { name: 'pricing_policy_revisions', tier: 'B', key: ['id'],
    columns: cols('id:uuid timezone:text rounding:text tax_kind:text tax_rate_bps:int currency:text status:text approval_note:text created_at:ts'), withheld: [] },
  { name: 'plan_revisions', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid plan_id:uuid version:int edit_revision:int name:text'), json('audience', AUDIENCE), ...cols('audience_customer_id:text status:text available:bool term_months:int currency:text'),
      json('prices', PRICE), json('platform_limits', MAP), json('included_bundle_revision_ids', true), json('optional_bundle_revision_ids', true),
      ...cols('included_extra_branches:int'), json('extra_branch_prices', PRICE), ...cols('extra_branches_limit:int policy_revision_id:uuid trial_days:int grace_days:int auto_suspend:bool auto_renew_allowed:bool content_digest:text validated_digest:text created_at:ts published_at:ts included_users:int included_storage_mb:int'),
      json('user_prices', PRICE), json('storage_prices', PRICE), ...cols('storage_step_mb:int storage_step_threshold_mb:int storage_large_step_mb:int')],
    withheld: [], exclusions: [{ reason: 'draft_revision', where: "status = 'draft'", listIds: true }],
    refs: [{ column: 'plan_id', to: ['commercial_plans.id'] }, { column: 'policy_revision_id', to: ['pricing_policy_revisions.id'] }] },
  { name: 'bundle_revisions', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid bundle_id:uuid version:int edit_revision:int name:text description:text'), json('audience', AUDIENCE), ...cols('audience_customer_id:text status:text available:bool catalog_release_id:uuid'),
      json('selections', { app_id: true, feature_keys: true }), json('domain_limits', MAP), json('prices', PRICE), ...cols('content_digest:text validated_digest:text created_at:ts published_at:ts')],
    withheld: [], exclusions: [{ reason: 'draft_revision', where: "status = 'draft'", listIds: true }],
    refs: [{ column: 'bundle_id', to: ['commercial_bundles.id'] }, { column: 'catalog_release_id', to: ['catalog_releases.id'] }] },
  { name: 'commercial_plans', tier: 'B', key: ['id'], columns: cols('id:uuid created_at:ts next_version:int'), withheld: [] },
  { name: 'commercial_bundles', tier: 'B', key: ['id'], columns: cols('id:uuid created_at:ts next_version:int'), withheld: [] },
  { name: 'revision_references', tier: 'B', key: ['revision_id', 'referenced_by_kind', 'referenced_by_id'],
    columns: cols('revision_id:uuid revision_kind:text referenced_by_kind:text referenced_by_id:text created_at:ts'), withheld: [] },
  { name: 'catalog_releases', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid catalog_version:text'), json('applications', CATALOG_APPLICATION), json('base_modules', true), ...cols('source_digest:text artifact_digest:text created_at:ts')],
    withheld: [] },
  { name: 'fulfillment_effects', tier: 'B', key: ['id'],
    columns: cols('id:uuid order_id:uuid observed_digest:text applied_at:ts created_at:ts'),
    withheld: [...withheld('a host job or operation identifier: infrastructure, not a billing record', 'job_id', 'operation_id'),
      { column: 'receipt', reason: 'the host\'s delivery receipt: operational detail; its digest is kept as observed_digest' }],
    refs: [{ column: 'order_id', to: ['orders.id'] }] },
  { name: 'commercial_branches', tier: 'B', key: ['id'],
    columns: cols('id:uuid subscription_id:uuid tenant_id:uuid name:text kind:text billing:text state:text order_id:uuid activated_at:ts archived_at:ts created_at:ts read_only:bool'),
    withheld: withheld(INFRA, 'odoo_company_id', 'operation_id'),
    refs: [{ column: 'subscription_id', to: ['subscriptions.id'] }, { column: 'tenant_id', to: ['tenants.id'] }, { column: 'order_id', to: ['orders.id'] }] },
  { name: 'branch_quote_requests', tier: 'B', key: ['quote_id'],
    columns: [...cols('quote_id:uuid subscription_id:uuid'), json('adds', { name: true }), json('archive', true), ...cols('quoted_paid:int created_at:ts'), json('restore', true)],
    withheld: [], refs: [{ column: 'quote_id', to: ['commercial_quotes.id'] }, { column: 'subscription_id', to: ['subscriptions.id'] }] },
  { name: 'ai_billing_settings', tier: 'B', key: ['singleton'],
    columns: cols('singleton:bool topup_amounts_minor:intarray topup_minimum_minor:int usd_rate:numeric trial_allowance_minor:int monthly_allowance_minor:int updated_by:text updated_at:ts'), withheld: [] },
  { name: 'tenant_deletion_steps', tier: 'B', key: ['request_id', 'step'],
    columns: cols('request_id:uuid step:text state:text intent:text attempts:int failures:int started_at:ts finished_at:ts next_attempt_at:ts error_code:text'),
    withheld: [{ column: 'evidence', reason: 'free-form evidence of a deletion step: it may name recipients or hosts, so only the step ledger is kept' }],
    refs: [{ column: 'request_id', to: ['tenant_deletion_requests.id'] }] },
  { name: 'entitlement_releases', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid control_tenant_id:uuid source:text revision_id:uuid'), json('entitlement', ENTITLEMENT), ...cols('authorized:bool applied_at:ts created_at:ts')],
    withheld: [], refs: [{ column: 'control_tenant_id', to: ['tenants.id'] }, { column: 'revision_id', to: ['subscription_revisions.id'], when: { column: 'source', value: 'billing' } }],
    note: 'revision_id names a subscription revision only in a release of the source billing; the other sources give every release a fresh id of its own.' },
  { name: 'entitlement_state', tier: 'B', key: ['control_tenant_id'],
    columns: cols('control_tenant_id:uuid applied_release_id:uuid status:text suspension_reason:text ended_at:ts coverage_revision:int source:text'),
    withheld: withheld('retry bookkeeping of the status push to the tenant, not a billing record', 'status_pushed', 'suspension_reason_pushed', 'status_failures', 'status_next_at', 'status_pending_since'),
    refs: [{ column: 'control_tenant_id', to: ['tenants.id'] }, { column: 'applied_release_id', to: ['entitlement_releases.id'] }] },
  { name: 'entitlement_source_switches', tier: 'B', key: ['id'],
    columns: cols('id:uuid control_tenant_id:uuid from_source:text to_source:text actor:text reason:text created_at:ts'),
    withheld: [], refs: [{ column: 'control_tenant_id', to: ['tenants.id'] }] },
  { name: 'billing_source_subscriptions', tier: 'B', key: ['subscription_id'],
    columns: [...cols('subscription_id:bigint revision:int'), { name: 'snapshot', type: 'json', json: { tree: SOURCE_SNAPSHOT }, sql: stripped('snapshot', SOURCE_SNAPSHOT_WITHHELD) },
      ...cols('origin:text stored_at:ts pull_seen_revision:int external_ref:text customer_ref:text status:text control_tenant_id:uuid bound_at:ts hold:text held_since:ts founding_mode:text erased_at:ts')],
    withheld: [...SOURCE_SNAPSHOT_WITHHELD, ...withheld(OPERATIONAL, 'evaluated_at', 'delivery_attempts', 'delivery_attempts_key')],
    refs: [{ column: 'control_tenant_id', to: ['tenants.id'] }],
    note: 'The latest snapshot of each subscription of the Liwan instance, which bills these customers. Its ids are that instance\'s, not subscriptions.id.' },
  { name: 'billing_source_activations', tier: 'B', key: ['id'],
    columns: cols('id:uuid subscription_id:bigint kind:text actor:text reason:text revision:int valid_until:date created_at:ts ended_at:ts end_cause:text ended_by:text'),
    withheld: [], refs: [{ column: 'subscription_id', to: ['billing_source_subscriptions.subscription_id'] }] },
  { name: 'billing_source_founding_retries', tier: 'B', key: ['subscription_id'],
    columns: cols('subscription_id:bigint source_revision:bigint retry_before:ts requested_at:ts state:text completed_at:ts'),
    withheld: [...withheld(INFRA, 'job_id'), ...withheld(OPERATIONAL, 'request_id', 'queued_fence', 'issuer', 'actor_uid'),
      ...withheld('operator identity and free-form request or failure detail: personal or operational, not delivery evidence', 'operator', 'reason', 'error')],
    refs: [{ column: 'subscription_id', to: ['billing_source_subscriptions.subscription_id'] }],
    note: 'The latest retry decision and source-owned deadline per subscription; the unique subscription id is the archive key instead of the host job id.' },
  { name: 'billing_source_founding_executions', tier: 'B', key: ['subscription_id'],
    columns: cols('subscription_id:bigint source_revision:bigint request_id:uuid control_tenant_id:uuid deadline_at:ts state:text created_at:ts updated_at:ts'),
    withheld: [...withheld(INFRA, 'job_id', 'attempt_id', 'fence', 'database_name', 'filestore', 'host', 'execution_id', 'generation', 'closure_receipt_id'),
      ...withheld('digests of the physical payload and personal founding data: operational, not billing evidence', 'payload_digest', 'founding_digest')],
    refs: [{ column: 'subscription_id', to: ['billing_source_subscriptions.subscription_id'] }, { column: 'request_id', to: ['shared_onboardings.request_id'] },
      { column: 'control_tenant_id', to: ['tenants.id'] }],
    note: 'Delivery or closure state and deadline of the original founding; the unique subscription id replaces the host job id as archive key. No physical execution grant or personal payload is archived.' },
  { name: 'billing_source_pack_credits', tier: 'B', key: ['invoice_id', 'line_no'],
    columns: cols('invoice_id:bigint line_no:int customer_ref:text product_code:text quantity:numeric state:text cause:text kind:text amount:bigint control_tenant_id:uuid created_at:ts credited_at:ts'),
    withheld: [], refs: [{ column: 'control_tenant_id', to: ['tenants.id'] }],
    note: 'invoice_id is the id of a paid invoice in the Liwan instance, not invoices.id. amount is AI cost units (kind ai) or MB of storage (kind storage).' },
  { name: 'billing_source_writebacks', tier: 'B', key: ['subscription_id', 'kind'],
    columns: [...cols('subscription_id:bigint kind:text'), { name: 'body', type: 'json', json: { tree: { state: true, reason: true } }, sql: stripped('body', WRITEBACK_WITHHELD) }, ...cols('reported_at:ts acknowledged_at:ts')],
    withheld: [...WRITEBACK_WITHHELD, ...withheld(OPERATIONAL, 'attempts', 'next_attempt_at', 'last_error')],
    exclusions: [{ reason: 'usage_report', where: "kind = 'usage'" }],
    refs: [{ column: 'subscription_id', to: ['billing_source_subscriptions.subscription_id'] }],
    note: 'Only delivery rows are archived: what the Liwan instance was told about the delivery it bills for (a failed first delivery starts its refund clock). Usage rows are telemetry, overwritten every hour.' },
  { name: 'billing_source_issues', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid kind:text subject:text'), json('detail', ISSUE_DETAIL), ...cols('opened_at:ts resolved_at:ts')],
    withheld: [], note: 'Resolved issues are deleted 90 days after they were resolved.' },
  { name: 'commercial_outbox', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid kind:text aggregate_id:text dedupe_key:text'),
      { name: 'payload', type: 'json', json: { tree: OUTBOX_PAYLOAD },
        sql: "((payload - 'error' - 'token') || CASE WHEN payload ? 'error' THEN '{\"had_error\": true}'::jsonb ELSE '{}'::jsonb END)::text" },
      ...cols('status:text created_at:ts processed_at:ts attempts:int next_attempt_at:ts')],
    withheld: [{ column: 'payload.error', reason: 'free text of a failure, which can quote a provider answer: only had_error is kept' },
      { column: 'payload.token', reason: 'a sealed card token waiting for deletion: never archived' }],
    exclusions: [{ reason: 'outbox_kind_not_billing', where: "kind NOT IN ('reconcile.refund', 'payment.intervention')" }],
    note: 'Only reconcile.refund and payment.intervention rows are archived: the money that was left to reconcile.' },
  { name: 'audit_events', tier: 'B', key: ['id'],
    columns: [...cols('id:uuid actor:text action:text step:text'),
      { name: 'subject', type: 'text', sql: `CASE WHEN ${FOUNDING_JOB_SUBJECT_WHERE} THEN NULL ELSE subject END` },
      ...cols('reason:text created_at:ts customer_id:uuid invoice_id:uuid receipt_id:uuid'), json('changes', CHANGES),
      { name: 'metadata', type: 'json', json: { tree: AUDIT_METADATA }, sql: AUDIT_METADATA_SQL }],
    withheld: [{ column: 'metadata.*', reason: 'operator-only detail beyond the allow-listed keys: dropped and counted in manifest.redactions' }],
    exclusions: [{ reason: 'not_billing_action', where: `NOT (action IN (${sqlList(BILLING_ACTIONS)}) OR customer_id IS NOT NULL OR invoice_id IS NOT NULL OR receipt_id IS NOT NULL)` }],
    refs: [{ column: 'customer_id', to: ['customers.id'] }, { column: 'invoice_id', to: ['invoices.id'] }, { column: 'receipt_id', to: ['payment_receipts.id'] }],
    note: `subject is NULL for these actions because it names a physical host job; redactions count the removed values: ${FOUNDING_JOB_ACTIONS.join(', ')}.` },
  { name: 'workspace_slugs', tier: 'B', key: ['slug'], columns: cols('slug:text customer_id:uuid state:text retired_at:ts created_at:ts'), withheld: [],
    refs: [{ column: 'customer_id', to: ['customers.id'] }] },
  { name: 'shared_onboardings', tier: 'B', key: ['request_id'], columns: cols('request_id:uuid control_tenant_id:uuid tenant_slug:text stage:text created_at:ts'),
    withheld: [...withheld(PERSONAL, 'admin_name', 'admin_login'),
      ...withheld('the customer\'s company and contact data on its way into the new workspace, and the digest of it: personal', 'founding', 'founding_sha256'), ...withheld(INFRA, 'issuer', 'actor_uid', 'request_digest', 'host', 'database_name', 'job_id', 'job_digest', 'error_code', 'recheck_failures', 'recheck_after')],
    refs: [{ column: 'control_tenant_id', to: ['tenants.id'] }] },
  { name: 'tenant_deletion_requests', tier: 'B', key: ['id'],
    columns: cols('id:uuid customer_id:uuid state:text requested_at:ts confirmed_at:ts due_at:ts deleted_at:ts withdrawn_at:ts plan_digest:text'),
    withheld: [...withheld('names or addresses the person who acted: personal', 'requested_by', 'requested_from', 'confirmed_by', 'confirmed_from', 'withdrawn_by', 'withdrawn_actor', 'withdrawn_from', 'withdraw_reason'),
      ...withheld('a confirmation code or its bookkeeping: a credential', 'code_seq', 'code_hash', 'code_expires_at', 'code_attempts'),
      ...withheld('the frozen deletion plan, which lists what is deleted where: infrastructure', 'plan'),
      ...withheld(OPERATIONAL, 'renewal_outcome', 'renewal_refusal', 'revision', 'hold_until', 'deleting_at', 'committed_at', 'due_marked_at', 'lease_until', 'fence', 'stuck_at', 'stuck_code', 'hold_notice_seq')],
    refs: [{ column: 'customer_id', to: ['customers.id'] }] },
  { name: 'schema_migrations', tier: 'B', key: ['version'], columns: cols('version:int applied_at:ts'), withheld: [] },
  { name: 'invoice_number_seq', tier: 'B', kind: 'sequence', key: [], columns: cols('last_value:bigint is_called:bool'), withheld: [],
    note: 'The state of the invoice number sequence: where the next number would start.' },
]

/** The customer and tenant identity rows are anchors: nearly every table points at them, so a table outside the archive pointing at them is not a billing table by that fact alone. */
export const ANCHOR_TABLES = ['customers', 'tenants']

/** Every table the archive deliberately leaves out, with the reason. A table that is in neither list aborts the run. */
export const NOT_BILLING: { name: string; reason: string }[] = [
  ...[ 'admin_invitations', 'vendor_invitations' ].map(name => ({ name, reason: 'invitation tokens: credentials, not billing records' })),
  ...['vendor_account_roles', 'vendor_accounts', 'vendor_auth_attempts', 'vendor_auth_challenges', 'vendor_passkeys', 'vendor_recovery_codes', 'vendor_sessions', 'vendor_totp']
    .map(name => ({ name, reason: 'operator accounts and their sign-in material: credentials' })),
  ...['ai_model', 'ai_provider', 'ai_provider_config', 'ai_route'].map(name => ({ name, reason: 'the AI router configuration, with provider keys: credentials and platform settings' })),
  { name: 'billing_source_pull_state', reason: 'the cursor, watermark and failure count of the reconciliation pull: worker state, with no customer, amount or date of cover' },
  { name: 'catalog_entries', reason: 'catalog source documents of the engine; the release rows keep their digests' },
  { name: 'control_plane_state', reason: 'platform markers of the control plane (only restored_at is read, for the manifest)' },
  ...['operations', 'operation_events', 'restore_approvals', 'tenant_storage', 'usage_collection_attempts', 'usage_snapshots'].map(name => ({ name, reason: 'tenant operations and usage telemetry' })),
  ...['demo_claims', 'demo_codes', 'demo_crm_readiness', 'demo_deliveries', 'demo_handoffs', 'demo_quotes', 'demo_registry_state', 'demo_requests', 'demo_sessions']
    .map(name => ({ name, reason: "disposable demos: visitors' requests and worker state, no customer and no billing record" })),
  { name: 'platform_actors', reason: 'which Liwan user holds which platform capability: access grants of staff' },
  { name: 'platform_audit_events', reason: 'the log of platform API calls (actor, capability, route, result): staff activity, not billing records' },
  { name: 'public_contact_requests', reason: 'site contact requests: personal data of leads' },
  { name: 'received_events', reason: 'deduplication ledger of inbound platform events' },
  ...['service_heartbeats', 'service_nonces'].map(name => ({ name, reason: 'service health and request nonces' })),
  ...['shared_backups', 'shared_job_abandonments', 'shared_job_events', 'shared_job_recoveries', 'shared_jobs', 'shared_odoo_backups', 'shared_odoo_restore_targets', 'shared_registry_audit',
    'shared_registry_bindings', 'shared_registry_hosts', 'shared_registry_state', 'shared_restore_approvals', 'shared_restore_publications', 'workspace_maintenance']
    .map(name => ({ name, reason: 'the shared hosting registry and its jobs: infrastructure' })),
  ...['operation_events_id_seq', 'shared_job_events_id_seq', 'usage_snapshots_id_seq', 'vendor_accounts_id_seq'].map(name => ({ name, reason: 'id sequence of a table that is not archived' })),
]

/** The registry entry of an archived table; an unknown name is a programming error. */
export const tableSpec = (name: string): TableSpec => {
  const spec = TABLES.find(t => t.name === name)
  if (!spec) throw new Error(`billing-archive: no such registry table ${name}`)
  return spec
}
