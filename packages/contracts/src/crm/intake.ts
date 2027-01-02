import { z } from 'zod'

// Lead intakes of `liwan_crm` (part P5 of the runs-on-itself plan): a named way leads enter the CRM from outside, either
// from a server (`server`, a secret integration key) or from a web form (`web_form`, a publishable key and a human
// check). The settings routes manage the intake; the lead route is what the outside caller posts to. Spec:
// docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md sections 8, 9 and 12.

export const CrmIntakeSubmissionPurposeSchema = z.enum(['any', 'registration', 'quote'])
export const CrmIntakeModeSchema = z.enum(['server', 'web_form'])
export const CrmIntakeDedupSchema = z.enum(['email', 'phone', 'email_or_phone'])
export const CrmIntakeHumanCheckSchema = z.enum(['off', 'turnstile'])

export const CRM_INTAKE_RATE_LIMIT_DEFAULT = 60
export const CRM_INTAKE_PER_CLIENT_LIMIT_DEFAULT = 5

const NAME = z.string().trim().min(1).max(200)
const RATE_LIMIT = z.number().int().min(1).max(600)
const PER_CLIENT_LIMIT = z.number().int().min(1).max(60)
const ID = z.number().int().positive()

const CrmIntakeTagSchema = z.strictObject({ id: ID, name: z.string() })

/** Mode decides the human check; a restricted purpose also needs server identity review. */
function checkIntakeConfiguration(value: {
  mode: z.infer<typeof CrmIntakeModeSchema>
  human_check: z.infer<typeof CrmIntakeHumanCheckSchema>
  allow_sales_requests: boolean
  submission_purpose: z.infer<typeof CrmIntakeSubmissionPurposeSchema>
}, ctx: z.RefinementCtx) {
  if (value.mode === 'web_form' && value.human_check !== 'turnstile') {
    ctx.addIssue({ code: 'custom', path: ['human_check'], message: 'a web form needs the Turnstile human check' })
  }
  if (value.mode === 'web_form' && value.allow_sales_requests) {
    ctx.addIssue({ code: 'custom', path: ['allow_sales_requests'], message: 'sales requests require a server intake' })
  }
  if (value.submission_purpose !== 'any' && (value.mode !== 'server' || !value.allow_sales_requests)) {
    ctx.addIssue({ code: 'custom', path: ['submission_purpose'], message: 'a restricted purpose requires a server intake with sales requests enabled' })
  }
  if (value.mode === 'server' && value.human_check === 'turnstile') {
    ctx.addIssue({ code: 'custom', path: ['human_check'], message: 'a server intake has no human check' })
  }
}

/** The intake as the settings API reads it. `mode` is fixed at create. */
export const CrmIntakeSchema = z.strictObject({
  id: ID,
  name: z.string().min(1).max(200),
  active: z.boolean(),
  mode: CrmIntakeModeSchema,
  source_id: ID,
  source_name: z.string(),
  /** The source's stable key, or null for a source without one. */
  source_code: z.string().nullable(),
  team_id: ID.nullable(),
  team_name: z.string().nullable(),
  user_id: ID.nullable(),
  user_name: z.string().nullable(),
  tag_ids: z.array(ID),
  tags: z.array(CrmIntakeTagSchema),
  dedup: CrmIntakeDedupSchema,
  business_email_only: z.boolean(),
  allow_sales_requests: z.boolean(),
  submission_purpose: CrmIntakeSubmissionPurposeSchema,
  human_check: CrmIntakeHumanCheckSchema,
  /** A usable Turnstile connection exists for the company. */
  human_check_available: z.boolean(),
  /** The connection's public site key, shown in the form snippet; null while none is connected. */
  turnstile_site_key: z.string().nullable(),
  rate_limit_per_minute: RATE_LIMIT,
  per_client_limit_per_minute: PER_CLIENT_LIMIT,
  /** Optimistic concurrency: a patch carries the revision it was made from; a stale one answers 409. */
  revision: z.number().int().min(1),
}).superRefine(checkIntakeConfiguration)

export const CrmIntakeListSchema = z.strictObject({
  items: z.array(CrmIntakeSchema),
  total: z.number().int().nonnegative(),
})

// The writable fields. `mode` is a create-only field: it never changes after the intake exists.
const writableFields = {
  name: NAME,
  active: z.boolean(),
  source_id: ID,
  team_id: ID.nullable(),
  user_id: ID.nullable(),
  tag_ids: z.array(ID),
  dedup: CrmIntakeDedupSchema,
  business_email_only: z.boolean(),
  allow_sales_requests: z.boolean(),
  submission_purpose: CrmIntakeSubmissionPurposeSchema,
  human_check: CrmIntakeHumanCheckSchema,
  rate_limit_per_minute: RATE_LIMIT,
  per_client_limit_per_minute: PER_CLIENT_LIMIT,
}

export const CrmIntakeCreateSchema = z.strictObject({
  mode: CrmIntakeModeSchema.default('server'),
  name: writableFields.name,
  source_id: writableFields.source_id,
  active: writableFields.active.default(true),
  team_id: writableFields.team_id.default(null),
  user_id: writableFields.user_id.default(null),
  tag_ids: writableFields.tag_ids.default([]),
  dedup: writableFields.dedup.default('email_or_phone'),
  business_email_only: writableFields.business_email_only.default(false),
  allow_sales_requests: writableFields.allow_sales_requests.default(false),
  submission_purpose: writableFields.submission_purpose.default('any'),
  human_check: writableFields.human_check.default('off'),
  rate_limit_per_minute: writableFields.rate_limit_per_minute.default(CRM_INTAKE_RATE_LIMIT_DEFAULT),
  per_client_limit_per_minute: writableFields.per_client_limit_per_minute.default(CRM_INTAKE_PER_CLIENT_LIMIT_DEFAULT),
}).superRefine(checkIntakeConfiguration)

/** Any subset of the writable fields, with the revision the draft was made from; `mode` is not patchable. */
export const CrmIntakePatchSchema = z.strictObject({
  ...Object.fromEntries(Object.entries(writableFields).map(([key, field]) => [key, field.optional()])) as { [K in keyof typeof writableFields]: z.ZodOptional<(typeof writableFields)[K]> },
  revision: z.number().int().min(1),
}).superRefine((value, ctx) => {
  // Other prerequisites depend on the stored intake; the server validates the merged state.
  if (value.submission_purpose && value.submission_purpose !== 'any' && value.allow_sales_requests === false) {
    ctx.addIssue({ code: 'custom', path: ['submission_purpose'], message: 'a restricted purpose requires sales requests enabled' })
  }
})

// ----- The lead route: what the outside caller posts to `POST /api/v1/integration/crm/leads` -----

/**
 * The body of one lead. Unknown fields are refused. At least one of email and phone is needed. The source, team,
 * owner and tags come from the intake the key is bound to, never from the body. `human_check_token` is the Turnstile
 * answer of a web form and is read only for a publishable key.
 */
export const CrmSalesRequestBodySchema = z.discriminatedUnion('contact', [
  z.strictObject({ id: z.uuid(), company: NAME.max(120), activity: NAME.max(120), contact: z.literal('registered') }),
  z.strictObject({ id: z.uuid(), company: NAME.max(120), activity: NAME.max(120), contact: z.literal('alternate'), contact_name: NAME.max(120), contact_mobile: z.string().regex(/^\+[1-9][0-9]{7,14}$/) }),
])

export const CrmLeadIntakeRequestSchema = z.strictObject({
  name: NAME,
  sales_request: CrmSalesRequestBodySchema.optional(),
  email: z.email().max(254).optional(),
  phone: z.string().max(32).optional(),
  company: z.string().max(200).optional(),
  message: z.string().max(5000).optional(),
  page_url: z.url().max(2048).refine(url => url.startsWith('https://'), 'page_url must be https').optional(),
  human_check_token: z.string().max(2048).optional(),
}).refine(body => Boolean(body.email) || Boolean(body.phone?.trim()), { path: ['email'], message: 'an email or a phone is needed' }).superRefine((body, ctx) => {
  if (!body.sales_request) return
  if (!body.email || !body.phone?.trim() || !body.company?.trim()) ctx.addIssue({ code: 'custom', path: ['sales_request'], message: 'the original registration identity is required' })
  if (body.message !== undefined || body.page_url !== undefined || body.human_check_token !== undefined) ctx.addIssue({ code: 'custom', path: ['sales_request'], message: 'a sales request accepts the original registration identity only' })
})

/** The answer is the same for a new and a matched lead; only a secret key also gets the lead's id. */
export const CrmLeadIntakeResponseSchema = z.union([
  z.strictObject({ status: z.literal('received'), lead_id: ID }),
  z.strictObject({ status: z.literal('received') }),
  z.strictObject({ status: z.literal('review') }),
])

export type CrmIntakeSubmissionPurpose = z.infer<typeof CrmIntakeSubmissionPurposeSchema>
export type CrmIntakeMode = z.infer<typeof CrmIntakeModeSchema>
export type CrmIntakeDedup = z.infer<typeof CrmIntakeDedupSchema>
export type CrmIntakeHumanCheck = z.infer<typeof CrmIntakeHumanCheckSchema>
export type CrmIntake = z.infer<typeof CrmIntakeSchema>
export type CrmIntakeList = z.infer<typeof CrmIntakeListSchema>
export type CrmIntakeCreate = z.input<typeof CrmIntakeCreateSchema>
export type CrmIntakePatch = z.infer<typeof CrmIntakePatchSchema>
export type CrmLeadIntakeRequest = z.infer<typeof CrmLeadIntakeRequestSchema>
export type CrmLeadIntakeResponse = z.infer<typeof CrmLeadIntakeResponseSchema>
