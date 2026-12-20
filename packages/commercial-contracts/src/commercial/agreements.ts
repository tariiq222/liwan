import { z } from 'zod'
import { AI_UNITS_MAX, MAX_MINOR } from './ai-topup.js'
import { orderSchema } from './orders.js'
import { cadenceSchema, INT4_MAX, listEnvelopeSchema, MAX_ENTITLEMENT_LIMIT, revisionIdSchema } from './schemas.js'

/**
 * The agreement: what a customer was sold, as one record the sales team writes and everything after the sale reads. It replaces plans, bundles, pricing
 * policies, customer terms and quotes. Amounts are minor units of the agreement's currency (`exponent` decimals), as everywhere. The tenant never sees the
 * guide price, the floor, the seller, the approver or a draft; `customerAgreementSchema` is the only shape a customer route answers with.
 */

export const AGREEMENT_MAX_APPS = 64
export const AGREEMENT_MAX_TERM_MONTHS = 120
export const AGREEMENT_MAX_TRIAL_DAYS = 90
export const AGREEMENT_MAX_EXTRA_BRANCHES = 1000
/** Storage is agreed in whole gigabytes, held in megabytes like the entitlement limit it becomes. */
export const AGREEMENT_STORAGE_UNIT_MB = 1024
export const AGREEMENT_PAGE_SIZE = 25

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
const instant = z.iso.datetime()
const sha = z.string().regex(/^[a-f0-9]{64}$/)
const reason = z.string().trim().min(3).max(1000)
const editRevision = z.number().int().positive().max(INT4_MAX)
const appId = z.string().regex(/^[a-z][a-z0-9_]*$/)
const minor = z.number().int().min(0).max(MAX_MINOR)

/** `renewal`: a change that takes effect on the renewal day instead of after payment. A first deal is always `now`. */
export const agreementStartsSchema = z.enum(['now', 'renewal'])
export const AGREEMENT_STATUSES = ['draft', 'issued', 'active', 'superseded', 'withdrawn', 'ended'] as const
export const agreementStatusSchema = z.enum(AGREEMENT_STATUSES)
export const agreementOriginSchema = z.enum(['deal', 'conversion'])

const termsFields = {
  catalog_release_id: revisionIdSchema,
  /** The applications sold: 1 to 64, each once. Which are sellable is the release's own flag, checked by the server. */
  apps: z.array(appId).min(1).max(AGREEMENT_MAX_APPS).refine(apps => new Set(apps).size === apps.length, 'agreement_apps_duplicated'),
  /** At least the required administrator. There is no upper cap. */
  users: z.number().int().min(1).max(MAX_ENTITLEMENT_LIMIT),
  storage_mb: z.number().int().min(AGREEMENT_STORAGE_UNIT_MB).max(MAX_ENTITLEMENT_LIMIT).refine(mb => mb % AGREEMENT_STORAGE_UNIT_MB === 0, 'agreement_storage_not_whole_gb'),
  extra_branches: z.number().int().min(0).max(AGREEMENT_MAX_EXTRA_BRANCHES),
  /** AI allowance units each cycle; null leaves the vendor's default. */
  ai_allowance_units: z.number().int().min(0).max(AI_UNITS_MAX).nullable(),
  /** 0 is no trial. */
  trial_days: z.number().int().min(0).max(AGREEMENT_MAX_TRIAL_DAYS),
  cadence: cadenceSchema,
  /** Exactly one of the two ends the agreement. */
  term_months: z.number().int().min(1).max(AGREEMENT_MAX_TERM_MONTHS).nullable(),
  end_date: isoDate.nullable(),
  /** The one agreed amount of a cycle, before any tax (there is none today). It is never repriced. */
  recurring_minor: minor,
  /** Billed once, with the first charge this agreement causes: the order of a change that starts now, the first renewal of one that starts at renewal, the first paid period of a first deal or of a change inside a trial. */
  setup_fee_minor: minor,
  currency: z.string().regex(/^[A-Z]{3}$/), exponent: z.number().int().min(0).max(4),
  starts: agreementStartsSchema,
}
const oneEnd = (t: { term_months: number | null; end_date: string | null }) => (t.term_months === null) !== (t.end_date === null)
const ONE_END = 'agreement_needs_one_end'

export const agreementTermsSchema = z.strictObject(termsFields).refine(oneEnd, { path: ['term_months'], message: ONE_END })
export type AgreementTerms = z.infer<typeof agreementTermsSchema>

/** What a conversion kept as it was sold before agreements: it may hold no application, and quantities no new deal may be written with. Only the read schemas take them. */
const asSold = z.number().int().min(0)
const soldFields = { apps: z.array(appId), storage_mb: asSold, extra_branches: asSold, trial_days: asSold, recurring_minor: asSold }

/** A seller or approver as the console shows them: the display name only, never an e-mail. */
export const agreementActorSchema = z.strictObject({ id: z.number().int().positive(), display_name: z.string() })

export const agreementSchema = z.strictObject({
  id: z.uuid(), customer_id: z.uuid(), version: z.number().int().positive(), origin: agreementOriginSchema, status: agreementStatusSchema,
  /** The revision an edit, issue, approval or withdrawal must quote; a stale one is refused with 409 `revision_conflict`. */
  edit_revision: z.number().int().positive(),
  /** Null only for a conversion of an existing subscription. */
  seller: agreementActorSchema.nullable(),
  /** Of a deal, what `agreementTermsSchema` takes; a conversion keeps what it was sold with. */
  terms: z.strictObject({ ...termsFields, ...soldFields }).refine(oneEnd, { path: ['term_months'], message: ONE_END }),
  /** Of the terms; it changes with every edit, and an approval is bound to it. */
  digest: sha, issued_at: instant.nullable(),
  /** What the guide prices say these terms cost a cycle, and the floor; null when a priced item is missing, which also needs approval. Console only. */
  guide_minor: z.number().int().min(0).nullable(), floor_minor: z.number().int().min(0).nullable(),
  needs_approval: z.boolean(),
  /** Set only while it covers the current digest. */
  approval: z.strictObject({ by: agreementActorSchema, at: instant }).nullable(),
  /** Whether it is issued and its order, if it has one, lets it be withdrawn: nobody paid it, or the money went back undelivered. */
  withdrawable: z.boolean(),
  created_at: instant,
}).refine(a => (a.origin === 'conversion') === (a.seller === null), { path: ['seller'], message: 'agreement_seller_mismatch' })
  .refine(a => a.origin === 'conversion' || agreementTermsSchema.safeParse(a.terms).success, { path: ['terms'], message: 'agreement_terms_invalid' })
export const agreementListSchema = listEnvelopeSchema(agreementSchema)

export const agreementListQuerySchema = z.strictObject({
  customer_id: z.uuid().optional(), status: agreementStatusSchema.optional(),
  page: z.string().regex(/^\d{1,5}$/).transform(Number).pipe(z.number().int().min(1).max(10000)).optional(),
})

/** POST /agreements: a new draft. The customer exists already (POST /customers). */
export const agreementDraftSchema = z.strictObject({ customer_id: z.uuid(), terms: agreementTermsSchema })
/** PATCH /agreements/{id}: replaces the terms of a draft; clears any approval. */
export const agreementEditSchema = z.strictObject({ edit_revision: editRevision, terms: agreementTermsSchema })

/** POST /agreements/{id}/issue. The same key and revision replay the first answer. */
export const agreementIssueRequestSchema = z.strictObject({ edit_revision: editRevision, idempotency_key: z.uuid() })
/** `order` is null when the agreement starts at renewal: its order is placed on the renewal day. */
export const agreementIssueAnswerSchema = z.strictObject({ agreement: agreementSchema, order: orderSchema.nullable(), replay: z.boolean() })

/** POST /agreements/{id}/withdraw: an issued agreement that is `withdrawable`. */
export const agreementWithdrawRequestSchema = z.strictObject({ edit_revision: editRevision, reason })
/** POST /agreements/{id}/approve: the owner approves the digest they were shown; a draft edited meanwhile has another digest and is refused. */
export const agreementApproveRequestSchema = z.strictObject({ edit_revision: editRevision, digest: sha, reason })

/** What the screens call an agreement. `awaiting_approval` is a draft that needs approval and has none; it is derived, never stored. */
export const agreementDisplayStateSchema = z.enum(['draft', 'awaiting_approval', 'issued', 'scheduled', 'active', 'superseded', 'withdrawn', 'ended'])
export type AgreementDisplayState = z.infer<typeof agreementDisplayStateSchema>
export function agreementDisplayState(a: Pick<z.infer<typeof agreementSchema>, 'status' | 'needs_approval' | 'approval'> & { terms: Pick<AgreementTerms, 'starts'> }): AgreementDisplayState {
  if (a.status === 'draft') return a.needs_approval && a.approval === null ? 'awaiting_approval' : 'draft'
  if (a.status === 'issued') return a.terms.starts === 'renewal' ? 'scheduled' : 'issued'
  return a.status
}

const { catalog_release_id: _release, ...customerTermsFields } = termsFields
/** The tenant's view of its own agreement: what was agreed, nothing about how it was priced or who sold it. */
export const customerAgreementSchema = z.strictObject({
  id: z.uuid(), version: z.number().int().positive(), status: z.enum(['issued', 'active']), issued_at: instant, ...customerTermsFields, ...soldFields,
}).refine(oneEnd, { path: ['term_months'], message: ONE_END })
/** GET /v1/customer/agreement: the agreement in force, and the issued one that has not taken effect yet (an unpaid first deal, or a change that waits for renewal). */
export const customerAgreementAnswerSchema = z.strictObject({ active: customerAgreementSchema.nullable(), pending: customerAgreementSchema.nullable() })

/** `app:<id>` is one sold application; the others are a unit of capacity. */
export const guidePriceItemSchema = z.string().regex(/^(?:app:[a-z][a-z0-9_]*|user|storage_gb|branch)$/)
/** The quantity of each capacity item the price of the applications already covers (owner decision 2026-12-19: 3 users and 10 GB). They are the values the server seeds and the form proposes, never applied by a function. */
export const GUIDE_INCLUDED_DEFAULTS = { user: 3, storage_gb: 10, branch: 0 } as const
export const guidePriceSchema = z.strictObject({
  item: guidePriceItemSchema, unit: z.enum(['month', 'year']),
  guide_minor: minor, floor_minor: minor, currency: z.string().regex(/^[A-Z]{3}$/), exponent: z.number().int().min(0).max(4),
  /** The whole quantity that costs nothing before this price applies; 0 for an application. */
  included: z.number().int().min(0).max(MAX_ENTITLEMENT_LIMIT),
}).refine(p => p.guide_minor >= p.floor_minor, { path: ['floor_minor'], message: 'guide_price_below_floor' })
  .refine(p => p.included === 0 || !p.item.startsWith('app:'), { path: ['included'], message: 'guide_price_app_included' })
/** PUT /guide-prices replaces the whole table: one row per item and unit, one currency. */
export const guidePricePutSchema = z.strictObject({ items: z.array(guidePriceSchema).max(400), reason })
  .refine(b => new Set(b.items.map(p => `${p.item}|${p.unit}`)).size === b.items.length, { path: ['items'], message: 'guide_price_duplicated' })
  .refine(b => new Set(b.items.map(p => `${p.currency}|${p.exponent}`)).size <= 1, { path: ['items'], message: 'guide_price_currency_mixed' })
/** The answer of GET and PUT. `ai_default_units` is the AI allowance a deal gets without naming one; more than it needs approval (`needsApproval`). */
export const guidePriceListSchema = z.strictObject({ ...listEnvelopeSchema(guidePriceSchema).shape, ai_default_units: z.number().int().min(0) })

/** Every agreement route's own refusal, with its HTTP status; the codes of the usage and entitlement checks keep their names. Generic ones (`forbidden`, `step_up_required`, `not_found`, `invalid`) are listed for completeness. */
export const AGREEMENT_REFUSALS = {
  forbidden: 403, step_up_required: 403, not_found: 404, invalid: 422,
  revision_conflict: 409, approval_required: 409, agreement_open: 409, agreement_not_draft: 409, agreement_not_issued: 409, agreement_paid: 409,
  idempotency_conflict: 409, subscription_change_pending: 409, subscription_suspended: 409, subscription_cancelled: 409, subscription_cancelling: 409,
  tenant_retiring: 409, trial_ending: 409, usage_unavailable: 409, workspace_slug_unavailable: 409,
  change_starts_at_renewal: 422, admin_login_required: 422, downgrade_below_usage: 422, release_missing: 422, unknown_app: 422, app_not_sellable: 422,
  dependency_missing: 422, app_conflict: 422, currency_mismatch: 422, invalid_billing_period: 422, agreement_end_too_early: 422, workspace_slug_invalid: 422, workspace_slug_reserved: 422,
} as const
export const AGREEMENT_REFUSAL_CODES = Object.keys(AGREEMENT_REFUSALS) as [keyof typeof AGREEMENT_REFUSALS, ...(keyof typeof AGREEMENT_REFUSALS)[]]
export const agreementRefusalCodeSchema = z.enum(AGREEMENT_REFUSAL_CODES)
export type AgreementRefusalCode = z.infer<typeof agreementRefusalCodeSchema>

export type Agreement = z.infer<typeof agreementSchema>
export type AgreementStatus = z.infer<typeof agreementStatusSchema>
export type AgreementDraft = z.infer<typeof agreementDraftSchema>
export type AgreementEdit = z.infer<typeof agreementEditSchema>
export type AgreementIssueRequest = z.infer<typeof agreementIssueRequestSchema>
export type AgreementIssueAnswer = z.infer<typeof agreementIssueAnswerSchema>
export type AgreementWithdrawRequest = z.infer<typeof agreementWithdrawRequestSchema>
export type AgreementApproveRequest = z.infer<typeof agreementApproveRequestSchema>
export type CustomerAgreement = z.infer<typeof customerAgreementSchema>
export type CustomerAgreementAnswer = z.infer<typeof customerAgreementAnswerSchema>
export type GuidePrice = z.infer<typeof guidePriceSchema>
export type GuidePriceList = z.infer<typeof guidePriceListSchema>
export type GuidePricePut = z.infer<typeof guidePricePutSchema>
