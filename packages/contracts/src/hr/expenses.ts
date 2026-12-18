import { z } from 'zod'
import { ApiErrorSchema } from '../common/error'
import { PersonRefSchema } from '../common/person'
import { HrRefSchema } from './ref'

/**
 * Expense claims and custody (`/api/v1/hr/expenses/...`). The HR side owns settings, categories, claims and
 * custody up to approval; the `liwan_hr_expense_finance` bridge adds posting, payments, custody issue, return
 * and close. Every `finance` block and every finance route is absent (null, or 404) without the bridge.
 */
const isoDate = z.iso.date()
const recordId = z.number().int().positive()
const revision = z.number().int().positive()
const trimmed = z.string().trim().min(1)
const amount = z.number().positive()
const currency = z.string().length(3)
const total = z.number().int().nonnegative()
const requirePatchField = (value: object) => Object.keys(value).length > 1

const list = <T extends z.ZodType>(item: T) => z.object({ items: z.array(item), total }).strict()

// ---- Vocabularies ----
export const HR_EXPENSE_CLAIM_STATES = ['draft', 'submitted', 'approved', 'refused', 'cancelled', 'posted', 'paid'] as const
export const HrExpenseClaimStateSchema = z.enum(HR_EXPENSE_CLAIM_STATES)
export const HR_EXPENSE_FUNDINGS = ['out_of_pocket', 'custody'] as const
export const HrExpenseFundingSchema = z.enum(HR_EXPENSE_FUNDINGS)
/** The company policy for claim approval: none, the direct manager, or a published approval process. */
export const HR_EXPENSE_CLAIM_APPROVALS = ['off', 'manager', 'process'] as const
export const HrExpenseClaimApprovalSchema = z.enum(HR_EXPENSE_CLAIM_APPROVALS)
/** How one claim was approved, fixed at submit: `auto` when the policy is off or the total is under the threshold. */
export const HR_EXPENSE_APPROVAL_MODES = ['auto', 'manager', 'process'] as const
export const HrExpenseApprovalModeSchema = z.enum(HR_EXPENSE_APPROVAL_MODES)
export const HR_EXPENSE_RECEIPT_POLICIES = ['off', 'above_amount', 'always'] as const
export const HrExpenseReceiptPolicySchema = z.enum(HR_EXPENSE_RECEIPT_POLICIES)
export const HR_CUSTODY_MODES = ['off', 'on'] as const
export const HrCustodyModeSchema = z.enum(HR_CUSTODY_MODES)
export const HR_CUSTODY_STATES = ['draft', 'issued', 'closed', 'cancelled'] as const
export const HrCustodyStateSchema = z.enum(HR_CUSTODY_STATES)
/**
 * What the caller may do with a claim now (`allowed_actions`); `post` and `pay` appear only with the finance bridge.
 * `refuse` is offered on a submitted claim to its decider and on an approved, unposted one to an approve holder who is not the claimant.
 */
export const HR_EXPENSE_CLAIM_ACTIONS = ['edit', 'submit', 'withdraw', 'cancel', 'approve', 'refuse', 'post', 'pay'] as const
export const HrExpenseClaimActionSchema = z.enum(HR_EXPENSE_CLAIM_ACTIONS)
/** What the caller may do with a custody now; `issue`, `return` and `close` appear only with the finance bridge. */
export const HR_CUSTODY_ACTIONS = ['edit', 'cancel', 'issue', 'return', 'close'] as const
export const HrCustodyActionSchema = z.enum(HR_CUSTODY_ACTIONS)

/** The `code` of a 4xx answer of these routes (403, 404, 409 and 422). */
export const HR_EXPENSE_ERROR_CODES = [
  'forbidden', 'not_found', 'conflict', 'invalid',
  'custody_open', 'custody_off', 'governed_by_process',
  'receipt_required', 'custody_insufficient', 'custody_limit_exceeded', 'no_approver',
  'process_required', 'approval_process_missing',
  'settings_incomplete', 'finance_required', 'period_locked',
  // What the posting gate refuses on the bridge routes: the entry or payment was already booked, waits for or lacks a finance approval, or needs another user.
  'duplicate', 'invalid_state', 'approval_required', 'approval_stale', 'approval_frozen', 'segregation_violation',
] as const
export const HrExpenseErrorCodeSchema = z.enum(HR_EXPENSE_ERROR_CODES)
export const HrExpenseErrorSchema = ApiErrorSchema.extend({ code: HrExpenseErrorCodeSchema })

// ---- Settings (GET/PATCH /settings; per company, `hr.expenses.config` to change) ----
const settingsPolicy = {
  claim_approval: HrExpenseClaimApprovalSchema,
  /** A claim whose total is under this skips approval; null means every claim is approved. */
  claim_threshold: amount.nullable(),
  /** The published approval process (kind `hr_expense_claim`); required when `claim_approval` is `process`. */
  process: HrRefSchema.nullable(),
  receipt_required: HrExpenseReceiptPolicySchema,
  /** The amount of a single expense (one claim line) above which a receipt is required under `above_amount`. */
  receipt_threshold: amount.nullable(),
  custody: HrCustodyModeSchema,
  /** The most an employee may hold in open custody; null means no limit. */
  custody_limit_per_employee: amount.nullable(),
}

export const HrExpenseSettingsSchema = z.object({
  ...settingsPolicy,
  currency,
  /** 0 until the company saves its first policy. */
  revision: z.number().int().nonnegative(),
}).strict()

/** What a PATCH sends: the fields it changes (null clears a threshold, limit or process) and the revision it read. */
export const HrExpenseSettingsPatchSchema = z.object({
  claim_approval: settingsPolicy.claim_approval,
  claim_threshold: settingsPolicy.claim_threshold,
  process_id: recordId.nullable(),
  receipt_required: settingsPolicy.receipt_required,
  receipt_threshold: settingsPolicy.receipt_threshold,
  custody: settingsPolicy.custody,
  custody_limit_per_employee: settingsPolicy.custody_limit_per_employee,
}).partial().extend({ revision: z.number().int().nonnegative() }).strict()
  .refine(requirePatchField, { message: 'At least one field is required' })

/** The accounting side of the settings (GET/PATCH /finance-settings, bridge only). */
export const HrExpenseFinanceSettingsSchema = z.object({
  journal: HrRefSchema.nullable(),
  employee_payable_account: HrRefSchema.nullable(),
  custody_account: HrRefSchema.nullable(),
  /** The revision of the company's expense settings row, shared with the policy; 0 until it is first saved. */
  revision: z.number().int().nonnegative(),
}).strict()

/** What a PATCH sends: the mapping fields it changes (null clears one) and the revision it read. */
export const HrExpenseFinanceSettingsPatchSchema = z.object({
  journal_id: recordId.nullable(),
  employee_payable_account_id: recordId.nullable(),
  custody_account_id: recordId.nullable(),
}).partial().extend({ revision: z.number().int().nonnegative() }).strict()
  .refine(requirePatchField, { message: 'At least one field is required' })

// ---- Accounting links (null without the bridge) ----
/** The accounting records of a claim, or of a custody return; filled by the bridge only. */
export const HrExpenseFinanceSchema = z.object({
  entry_id: recordId.nullable(),
  entry_name: z.string().nullable(),
  payment_id: recordId.nullable(),
  payment_name: z.string().nullable(),
  draft_entry_id: recordId.nullable().optional(),
  draft_payment_id: recordId.nullable().optional(),
}).strict()

// ---- Categories (GET/POST /categories, PATCH /categories/{id}) ----
export const HrExpenseCategorySchema = z.object({
  id: recordId,
  name: z.string(),
  active: z.boolean(),
  sequence: z.number().int(),
  /** Overrides the company receipt policy for this category; null follows the policy. */
  requires_receipt: z.boolean().nullable(),
  /** The expense account and analytic account the bridge posts to; null without the bridge. */
  finance: z.object({ account: HrRefSchema.nullable(), analytic_account: HrRefSchema.nullable() }).strict().nullable(),
  revision,
}).strict()

export const HrExpenseCategoryListSchema = list(HrExpenseCategorySchema)

export const HrExpenseCategoryCreateSchema = z.object({
  name: trimmed.max(100),
  sequence: z.number().int().optional(),
  requires_receipt: z.boolean().nullable().optional(),
  // Accepted only with the bridge.
  account_id: recordId.nullable().optional(),
  analytic_account_id: recordId.nullable().optional(),
}).strict()

export const HrExpenseCategoryPatchSchema = HrExpenseCategoryCreateSchema.partial().extend({
  active: z.boolean().optional(),
  revision,
}).strict().refine(requirePatchField, { message: 'At least one field is required' })

// ---- Receipts ----
/** A receipt on a claim line, the shape every attachment answers (`url` is the capability-checked download route). */
export const HrExpenseAttachmentSchema = z.object({
  id: recordId,
  name: z.string().min(1),
  mimetype: z.string(),
  url: z.string().min(1),
}).strict()

export const HrExpenseAttachmentListSchema = list(HrExpenseAttachmentSchema)

/** Upload to `POST /claims/{id}/lines/{line_id}/attachments`; a draft claim of the caller only. */
export const HrExpenseAttachmentUploadSchema = z.object({
  name: trimmed,
  mimetype: z.string().trim().min(1).optional(),
  data: z.string().min(1),
}).strict()

// ---- Claims ----
export const HrExpenseLineSchema = z.object({
  id: recordId,
  date: isoDate,
  category: HrRefSchema,
  description: z.string(),
  merchant: z.string().nullable(),
  amount,
  attachments: z.array(HrExpenseAttachmentSchema),
}).strict()

/** The approval of a submitted claim; `request_id` and `state` are set in `process` mode only. */
export const HrExpenseApprovalSchema = z.object({
  mode: HrExpenseApprovalModeSchema,
  request_id: recordId.nullable(),
  state: z.enum(['draft', 'pending', 'returned', 'rejected', 'withdrawn', 'done']).nullable(),
  /** In `process` mode the review goes through the approval request, not the direct approve and refuse routes. */
  can_review: z.boolean(),
  steps: z.array(z.object({
    sequence: z.number().int().positive(),
    name: z.string(),
    reviewers: z.array(PersonRefSchema),
    status: z.enum(['waiting', 'pending', 'approved', 'rejected', 'cancel', 'skipped']),
  }).strict()),
}).strict()

const claimSummary = {
  id: recordId,
  name: z.string(),
  employee: HrRefSchema,
  date: isoDate,
  state: HrExpenseClaimStateSchema,
  funding: HrExpenseFundingSchema,
  custody: HrRefSchema.nullable(),
  total: z.number().nonnegative(),
  currency,
  line_count: z.number().int().nonnegative(),
  /** Fixed at submit; null while the claim is a draft. */
  approval_mode: HrExpenseApprovalModeSchema.nullable(),
  submitted_at: z.iso.datetime().nullable(),
  revision,
}

// Query of the list route: `state`, `employee_id`, `mine`, `limit`, `offset`.
export const HrExpenseClaimSummarySchema = z.object(claimSummary).strict()
export const HrExpenseClaimListSchema = list(HrExpenseClaimSummarySchema)

export const HrExpenseClaimSchema = z.object({
  ...claimSummary,
  lines: z.array(HrExpenseLineSchema),
  approval: HrExpenseApprovalSchema.nullable(),
  decided_by: HrRefSchema.nullable(),
  decided_at: z.iso.datetime().nullable(),
  refused_by: HrRefSchema.nullable(),
  refused_at: z.iso.datetime().nullable(),
  refusal_reason: z.string().nullable(),
  allowed_actions: z.array(HrExpenseClaimActionSchema),
  finance: HrExpenseFinanceSchema.nullable(),
}).strict()

/**
 * A line a write sends. In a PATCH, `lines` replaces the whole set: a line with an `id` is updated, one without
 * is created, and an existing line left out is deleted with its receipts. Receipts are uploaded per line after it exists.
 */
export const HrExpenseLineWriteSchema = z.object({
  id: recordId.optional(),
  date: isoDate,
  category_id: recordId,
  description: z.string().trim().min(1).max(500),
  merchant: z.string().trim().max(200).nullable().optional(),
  amount,
}).strict()

const fundingMatchesCustody = (claim: { funding?: string | undefined, custody_id?: number | null | undefined }) =>
  claim.funding === undefined || (claim.funding === 'custody') === (claim.custody_id != null)
const FUNDING_CUSTODY = { message: 'a custody claim names its custody and an out-of-pocket claim names none', path: ['custody_id'] }

/** The claimant is the caller's own employee. A draft may have no line yet; submit needs at least one. */
export const HrExpenseClaimCreateSchema = z.object({
  date: isoDate,
  funding: HrExpenseFundingSchema,
  custody_id: recordId.nullable().optional(),
  lines: z.array(HrExpenseLineWriteSchema).optional(),
}).strict().refine(fundingMatchesCustody, FUNDING_CUSTODY)
  .refine(claim => claim.funding === 'out_of_pocket' || claim.custody_id != null, FUNDING_CUSTODY)

/** A draft only; every step below also carries the revision the caller read. */
export const HrExpenseClaimPatchSchema = z.object({
  date: isoDate.optional(),
  funding: HrExpenseFundingSchema.optional(),
  custody_id: recordId.nullable().optional(),
  lines: z.array(HrExpenseLineWriteSchema).optional(),
  revision,
}).strict().refine(requirePatchField, { message: 'At least one field is required' })
  .refine(fundingMatchesCustody, FUNDING_CUSTODY)

/** Submit, withdraw, cancel, approve and post (POST /claims/{id}/<action>). */
export const HrExpenseClaimRevisionSchema = z.object({ revision }).strict()
export const HrExpenseClaimRefuseSchema = z.object({ revision, reason: trimmed }).strict()
/**
 * POST /claims/{id}/approval (`process` mode): a reviewer of the approval process decides through its request;
 * `revision` is the claim's. A refusal needs its reason.
 */
export const HrExpenseClaimDecisionSchema = z.object({
  action: z.enum(['approve', 'refuse']),
  revision,
  reason: trimmed.optional(),
}).strict().refine(decision => decision.action === 'approve' || decision.reason !== undefined, {
  message: 'A refusal needs its reason', path: ['reason'],
})
/** POST /claims/{id}/payment (bridge): the bank or cash journal that pays the claimant, and the payment day. */
export const HrExpenseClaimPaymentSchema = z.object({ revision, journal_id: recordId, date: isoDate }).strict()

// ---- Posting preview (GET /claims/{id}/posting-preview, bridge) ----
export const HrExpensePostingLineSchema = z.object({
  account: z.object({ id: recordId, code: z.string(), name: z.string() }).strict(),
  analytic_account: HrRefSchema.nullable(),
  employee: HrRefSchema.nullable(),
  debit: z.number().nonnegative(),
  credit: z.number().nonnegative(),
}).strict()

export const HrExpensePostingPreviewSchema = z.object({
  date: isoDate,
  journal: HrRefSchema,
  funding: HrExpenseFundingSchema,
  lines: z.array(HrExpensePostingLineSchema),
  debit: z.number().nonnegative(),
  credit: z.number().nonnegative(),
  /** What blocks posting, the same codes as the 422 answers (`settings_incomplete`, `period_locked`). */
  warnings: z.array(z.object({ code: z.string() }).strict()),
}).strict()

// ---- Custody (GET/POST /custody, GET/PATCH /custody/{id}, POST /custody/{id}/cancel) ----
export const HrCustodyReturnSchema = z.object({
  id: recordId,
  date: isoDate,
  amount,
  note: z.string().nullable(),
  finance: HrExpenseFinanceSchema.nullable(),
}).strict()

export const HrCustodySchema = z.object({
  id: recordId,
  name: z.string(),
  employee: HrRefSchema,
  amount,
  purpose: z.string(),
  state: HrCustodyStateSchema,
  issued_at: z.iso.datetime().nullable(),
  /** What the employee still holds: the amount less posted custody claims and posted returns. */
  balance: z.number(),
  currency,
  returns: z.array(HrCustodyReturnSchema),
  allowed_actions: z.array(HrCustodyActionSchema),
  /** The issue payment; null before it is issued and without the bridge. */
  finance: HrExpenseFinanceSchema.nullable(),
  revision,
}).strict()

// Query of the list route: `state`, `employee_id`, `mine`, `limit`, `offset`.
export const HrCustodyListSchema = list(HrCustodySchema)

export const HrCustodyCreateSchema = z.object({
  employee_id: recordId,
  amount,
  purpose: trimmed,
}).strict()

/** A draft only. */
export const HrCustodyPatchSchema = z.object({
  amount: amount.optional(),
  purpose: trimmed.optional(),
  revision,
}).strict().refine(requirePatchField, { message: 'At least one field is required' })

/** POST /custody/{id}/cancel (a draft) and /close (balance 0, bridge). */
export const HrCustodyRevisionSchema = z.object({ revision }).strict()
/** POST /custody/{id}/issue (bridge): the outbound payment from this journal to the custody account. */
export const HrCustodyIssueSchema = z.object({ revision, journal_id: recordId, date: isoDate }).strict()
/** POST /custody/{id}/returns (bridge): the employee gives money back; the inbound payment lands in this journal. */
export const HrCustodyReturnCreateSchema = z.object({
  revision, journal_id: recordId, date: isoDate, amount, note: z.string().trim().min(1).optional(),
}).strict()

export type HrExpenseClaimState = z.infer<typeof HrExpenseClaimStateSchema>
export type HrExpenseFunding = z.infer<typeof HrExpenseFundingSchema>
export type HrExpenseClaimApproval = z.infer<typeof HrExpenseClaimApprovalSchema>
export type HrExpenseApprovalMode = z.infer<typeof HrExpenseApprovalModeSchema>
export type HrExpenseReceiptPolicy = z.infer<typeof HrExpenseReceiptPolicySchema>
export type HrCustodyMode = z.infer<typeof HrCustodyModeSchema>
export type HrCustodyState = z.infer<typeof HrCustodyStateSchema>
export type HrExpenseClaimAction = z.infer<typeof HrExpenseClaimActionSchema>
export type HrCustodyAction = z.infer<typeof HrCustodyActionSchema>
export type HrExpenseErrorCode = z.infer<typeof HrExpenseErrorCodeSchema>
export type HrExpenseError = z.infer<typeof HrExpenseErrorSchema>
export type HrExpenseSettings = z.infer<typeof HrExpenseSettingsSchema>
export type HrExpenseSettingsPatch = z.infer<typeof HrExpenseSettingsPatchSchema>
export type HrExpenseFinanceSettings = z.infer<typeof HrExpenseFinanceSettingsSchema>
export type HrExpenseFinanceSettingsPatch = z.infer<typeof HrExpenseFinanceSettingsPatchSchema>
export type HrExpenseFinance = z.infer<typeof HrExpenseFinanceSchema>
export type HrExpenseCategory = z.infer<typeof HrExpenseCategorySchema>
export type HrExpenseCategoryList = z.infer<typeof HrExpenseCategoryListSchema>
export type HrExpenseCategoryCreate = z.infer<typeof HrExpenseCategoryCreateSchema>
export type HrExpenseCategoryPatch = z.infer<typeof HrExpenseCategoryPatchSchema>
export type HrExpenseAttachment = z.infer<typeof HrExpenseAttachmentSchema>
export type HrExpenseAttachmentList = z.infer<typeof HrExpenseAttachmentListSchema>
export type HrExpenseAttachmentUpload = z.infer<typeof HrExpenseAttachmentUploadSchema>
export type HrExpenseLine = z.infer<typeof HrExpenseLineSchema>
export type HrExpenseLineWrite = z.infer<typeof HrExpenseLineWriteSchema>
export type HrExpenseApproval = z.infer<typeof HrExpenseApprovalSchema>
export type HrExpenseClaimSummary = z.infer<typeof HrExpenseClaimSummarySchema>
export type HrExpenseClaimList = z.infer<typeof HrExpenseClaimListSchema>
export type HrExpenseClaim = z.infer<typeof HrExpenseClaimSchema>
export type HrExpenseClaimCreate = z.infer<typeof HrExpenseClaimCreateSchema>
export type HrExpenseClaimPatch = z.infer<typeof HrExpenseClaimPatchSchema>
export type HrExpenseClaimRevision = z.infer<typeof HrExpenseClaimRevisionSchema>
export type HrExpenseClaimRefuse = z.infer<typeof HrExpenseClaimRefuseSchema>
export type HrExpenseClaimDecision = z.infer<typeof HrExpenseClaimDecisionSchema>
export type HrExpenseClaimPayment = z.infer<typeof HrExpenseClaimPaymentSchema>
export type HrExpensePostingLine = z.infer<typeof HrExpensePostingLineSchema>
export type HrExpensePostingPreview = z.infer<typeof HrExpensePostingPreviewSchema>
export type HrCustodyReturn = z.infer<typeof HrCustodyReturnSchema>
export type HrCustody = z.infer<typeof HrCustodySchema>
export type HrCustodyList = z.infer<typeof HrCustodyListSchema>
export type HrCustodyCreate = z.infer<typeof HrCustodyCreateSchema>
export type HrCustodyPatch = z.infer<typeof HrCustodyPatchSchema>
export type HrCustodyRevision = z.infer<typeof HrCustodyRevisionSchema>
export type HrCustodyIssue = z.infer<typeof HrCustodyIssueSchema>
export type HrCustodyReturnCreate = z.infer<typeof HrCustodyReturnCreateSchema>
