import { z } from 'zod'
import { FinanceCreditLimitAmountSchema } from './creditLimit'
import { FinanceRefSchema, id, PATCH_MESSAGE, revision } from './shared'

/**
 * The tenant's switches for the optional sections of Finance (`GET/PATCH /finance/settings`). Each is stored per company;
 * a section is open only when the tenant's entitlement (`finance.enabled`) and its switch both hold. ZATCA has no switch.
 */
export const FinanceModuleKeySchema = z.enum([
  'assets', 'budgets', 'analytic', 'multi_currency', 'recurring', 'cheques', 'approvals',
])

export const FINANCE_MODULE_KEYS = FinanceModuleKeySchema.options

const modules = z.object({
  assets: z.boolean(),
  budgets: z.boolean(),
  analytic: z.boolean(),
  multi_currency: z.boolean(),
  recurring: z.boolean(),
  cheques: z.boolean(),
  approvals: z.boolean(),
}).strict()

/** `GET /finance/sections`: the on/off map alone, for any signed-in tenant member (the settings need `finance.setup.read`). */
export const FinanceSectionsSchema = z.object({ modules }).strict()

/**
 * What a bank statement import does with lines dated inside a locked period: `refuse_file` refuses the whole file,
 * `import_open_lines` imports the lines of open periods and skips the locked ones (company scope; future imports only).
 */
export const FinanceStatementLockedLinesSchema = z.enum(['refuse_file', 'import_open_lines'])

/**
 * What fixed-asset depreciation does when an ordinary asset starts in a locked period: `carry_forward` carries missed
 * locked-period depreciation into the first open depreciation line, `refuse` refuses creating, editing or validating
 * ordinary assets whose depreciation falls in a locked period (company scope; future postings only).
 */
export const FinanceLockedDepreciationSchema = z.enum(['carry_forward', 'refuse'])

/**
 * What posting a purchase document (`in_invoice`, `in_refund`, `in_receipt`) does when its `invoice_date` lies in a
 * locked period: `first_open_period` keeps `invoice_date` and posts on the first open accounting date, `refuse` refuses
 * the document (company scope; future postings only; sale documents are always refused).
 */
export const FinanceLockedBillDateSchema = z.enum(['first_open_period', 'refuse'])

/**
 * What the automatic matching of a bank statement does (company scope; future matching only): `certain_only` reconciles
 * the lines with exactly one certain open item, `rules_with_review` also proposes the reconciliation rules on the lines
 * no open item settles, each proposal waiting for a person. Switching to `rules_with_review` turns every rule that would
 * reconcile by itself into a manual one; switching back removes the pending proposals and keeps the rules.
 */
export const FinanceAutoMatchScopeSchema = z.enum(['certain_only', 'rules_with_review'])
export const FinanceRecurringOnLockSchema = z.enum(['refuse_notify', 'next_open_day'])
export const FinanceFxRevaluationMethodSchema = z.enum(['open_items', 'account_balances'])
export const FinanceFxReversalSchema = z.enum(['next_day', 'none'])
/**
 * Withholding on settling a service bill of a non-resident vendor, for the exact company (not inherited): `off` no
 * prompt, `suggest` prompt and warn, `enforce` refuse the payment while a service line lacks its withholding tax.
 * Selected taxes are honoured in every mode; a change applies to future settlements only.
 */
export const FinanceVendorWithholdingSchema = z.enum(['off', 'suggest', 'enforce'])

/** Whether the company accepts cheque dates later than the payment date. */
export const FinanceChequesPostdatedSchema = z.enum(['off', 'on'])

/**
 * Customer credit limit enforcement for the exact company (`off` disabled, `warn` warn on SO confirm & customer invoice
 * post, `block` refuse SO confirm & warn on customer invoice post; credit notes are excluded).
 */
export const FinanceCreditLimitModeSchema = z.enum(['off', 'warn', 'block'])

/**
 * Whether a received customer cheque stays in the credit exposure until the bank collects it: `count` (default) adds
 * the posted incoming cheques that are in hand or deposited and not yet matched at the bank, `ignore` leaves the stock
 * exposure. A company setting read in the company of the document being checked; a new branch starts with a copy of
 * its parent's value. The cheques counted are the customer's across the main company and its branches.
 */
export const FinanceCreditOpenChequesSchema = z.enum(['count', 'ignore'])

export const FinancePostingKindSchema = z.enum(['customer_invoice', 'vendor_bill', 'payment', 'entry', 'payroll_entry', 'salary_payment', 'expense_entry', 'expense_payment'])
export const FinanceSegregationModeSchema = z.enum(['off', 'creator_cannot_post', 'create_approve_post'])
export const FinanceApprovalModeSchema = z.enum(['off', 'always', 'above_threshold'])
export const FinanceInvoiceDateOnPostSchema = z.enum(['keep', 'set_at_post'])
export const FinancePaymentPostingModeSchema = z.enum(['immediate', 'draft_then_post'])
export const FinanceBranchPolicySchema = z.enum(['inherit_parent', 'own'])

export const FinancePostingPolicySchema = z.object({
  segregation: FinanceSegregationModeSchema,
  approval: FinanceApprovalModeSchema,
  threshold: z.number().nonnegative(),
  process_id: id.nullable(),
}).strict()

export const FinanceCustomerInvoicePolicySchema = FinancePostingPolicySchema.extend({
  invoice_date_on_post: FinanceInvoiceDateOnPostSchema,
}).strict()

const hasChanges = (patch: object) => Object.values(patch).some(value => value !== undefined)

export const FinancePostingPolicyPatchSchema = FinancePostingPolicySchema.partial().strict()
  .refine(hasChanges, PATCH_MESSAGE)

const customerInvoicePolicyPatch = FinanceCustomerInvoicePolicySchema.partial().strict()
  .refine(hasChanges, PATCH_MESSAGE)

const policyMap = z.object({
  customer_invoice: FinanceCustomerInvoicePolicySchema,
  vendor_bill: FinancePostingPolicySchema,
  payment: FinancePostingPolicySchema,
  entry: FinancePostingPolicySchema,
  // Contributed by liwan_hr_finance; absent when not installed or not visible in scope.
  payroll_entry: FinancePostingPolicySchema.optional(),
  salary_payment: FinancePostingPolicySchema.optional(),
  // Contributed by liwan_hr_expense_finance; absent when not installed or not visible in scope.
  expense_entry: FinancePostingPolicySchema.optional(),
  expense_payment: FinancePostingPolicySchema.optional(),
}).strict()

const policyPatch = z.object({
  customer_invoice: customerInvoicePolicyPatch.optional(),
  vendor_bill: FinancePostingPolicyPatchSchema.optional(),
  payment: FinancePostingPolicyPatchSchema.optional(),
  entry: FinancePostingPolicyPatchSchema.optional(),
  payroll_entry: FinancePostingPolicyPatchSchema.optional(),
  salary_payment: FinancePostingPolicyPatchSchema.optional(),
  expense_entry: FinancePostingPolicyPatchSchema.optional(),
  expense_payment: FinancePostingPolicyPatchSchema.optional(),
}).strict().refine(hasChanges, PATCH_MESSAGE)

const inheritableSettings = z.object({
  payment_posting_mode: FinancePaymentPostingModeSchema,
  approved_invoice_max_age_days: z.number().int().nonnegative().nullable(),
  policy: policyMap,
}).strict()

export const FinanceApprovalSettingsSchema = inheritableSettings.extend({
  branch_policy: FinanceBranchPolicySchema,
  policy_source: FinanceRefSchema,
  policy_inherited: z.boolean(),
  policy_read_only: z.boolean(),
  effective_source_revision: revision,
  /** Local dormant values shown before reactivating own policy; never written through the effective source. */
  own_policy: inheritableSettings.nullable(),
  pending_approval_count: z.number().int().nonnegative(),
}).strict()

export const FINANCE_PAYMENT_REMINDER_OFFSET_MIN = -30
export const FINANCE_PAYMENT_REMINDER_OFFSET_MAX = 90
export const FINANCE_PAYMENT_REMINDER_MAX_COUNT = 6

/**
 * The payment reminder schedule: days relative to a customer invoice's due date (negative before it, 0 on it, positive
 * after it), sorted ascending and unique. The daily run mails the customer of each posted, unpaid invoice once per step.
 */
export const FinancePaymentReminderOffsetsSchema = z.array(
  z.number().int().min(FINANCE_PAYMENT_REMINDER_OFFSET_MIN).max(FINANCE_PAYMENT_REMINDER_OFFSET_MAX),
).min(1).max(FINANCE_PAYMENT_REMINDER_MAX_COUNT)
  .refine(offsets => new Set(offsets).size === offsets.length, { message: 'Each reminder day may appear once' })

/** `can_manage`: the caller holds `finance.setup.manage` in the working company and in its parent company (the working company itself for a root). */
export const FinanceSettingsSchema = FinanceApprovalSettingsSchema.extend({
  modules,
  statement_locked_lines: FinanceStatementLockedLinesSchema,
  locked_depreciation: FinanceLockedDepreciationSchema,
  locked_bill_date: FinanceLockedBillDateSchema,
  auto_match_scope: FinanceAutoMatchScopeSchema,
  recurring_on_lock: FinanceRecurringOnLockSchema,
  cheques_postdated: FinanceChequesPostdatedSchema,
  scheduled_document_count: z.number().int().nonnegative(),
  fx_revaluation_method: FinanceFxRevaluationMethodSchema,
  fx_reversal: FinanceFxReversalSchema,
  vendor_withholding: FinanceVendorWithholdingSchema,
  credit_limit_mode: FinanceCreditLimitModeSchema,
  credit_open_cheques: FinanceCreditOpenChequesSchema,
  account_default_credit_limit: FinanceCreditLimitAmountSchema,
  /** Off by default; the schedule defaults to `[-3, 0, 7]`. */
  payment_reminders_enabled: z.boolean(),
  payment_reminder_offsets: FinancePaymentReminderOffsetsSchema,
  can_manage: z.boolean(),
  revision: z.number().int().positive(),
}).strict()

const modulesPatch = modules.partial().strict().refine(hasChanges, PATCH_MESSAGE)

const settingsChanges = z.object({
  modules: modulesPatch.optional(),
  statement_locked_lines: FinanceStatementLockedLinesSchema.optional(),
  locked_depreciation: FinanceLockedDepreciationSchema.optional(),
  locked_bill_date: FinanceLockedBillDateSchema.optional(),
  auto_match_scope: FinanceAutoMatchScopeSchema.optional(),
  recurring_on_lock: FinanceRecurringOnLockSchema.optional(),
  cheques_postdated: FinanceChequesPostdatedSchema.optional(),
  fx_revaluation_method: FinanceFxRevaluationMethodSchema.optional(),
  fx_reversal: FinanceFxReversalSchema.optional(),
  vendor_withholding: FinanceVendorWithholdingSchema.optional(),
  credit_limit_mode: FinanceCreditLimitModeSchema.optional(),
  credit_open_cheques: FinanceCreditOpenChequesSchema.optional(),
  account_default_credit_limit: FinanceCreditLimitAmountSchema.optional(),
  payment_reminders_enabled: z.boolean().optional(),
  payment_reminder_offsets: FinancePaymentReminderOffsetsSchema.optional(),
  branch_policy: FinanceBranchPolicySchema.optional(),
  payment_posting_mode: FinancePaymentPostingModeSchema.optional(),
  approved_invoice_max_age_days: inheritableSettings.shape.approved_invoice_max_age_days.optional(),
  policy: policyPatch.optional(),
}).strict()

const needsApproval = (mode: FinanceApprovalMode | undefined) => mode === 'always' || mode === 'above_threshold'
const needsSeparateActor = (policy: FinancePostingPolicyPatch | undefined) => Boolean(policy && (
  needsApproval(policy.approval) || policy.segregation === 'creator_cannot_post' || policy.segregation === 'create_approve_post'
))

/** PATCH /finance/settings: the switches and/or policy choices to change (at least one), read at `revision` (409 `conflict` when it is stale). */
export const FinanceSettingsPatchSchema = settingsChanges.extend({
  revision: z.number().int().positive(),
  effective_source_revision: revision.optional(),
  confirm_own: z.boolean().optional(),
}).strict().superRefine((patch, ctx) => {
  const issue = (path: string[], message: string) => ctx.addIssue({ code: 'custom', path, message })
  if (!Object.keys(settingsChanges.shape).some(key => patch[key as keyof z.infer<typeof settingsChanges>] !== undefined)) {
    issue([], PATCH_MESSAGE.message)
  }
  if (patch.confirm_own !== undefined && patch.branch_policy !== 'own') {
    issue(['confirm_own'], 'Confirming a switch requires branch_policy to be own')
  }
  // Only refuse contradictions visible in this partial body. The server validates the merged company and branch policies.
  if (patch.modules?.cheques === false && patch.cheques_postdated === 'on') {
    issue(['cheques_postdated'], 'Enable the cheques module to accept postdated cheques')
  }
  for (const kind of FinancePostingKindSchema.options) {
    const policy = patch.policy?.[kind]
    if (!policy) continue
    const threeWay = policy.segregation === 'create_approve_post'
    if (threeWay && policy.approval === 'off') {
      issue(['policy', kind, 'approval'], 'Three-way segregation requires approval')
    }
    if ((threeWay || needsApproval(policy.approval)) && policy.process_id === null) {
      issue(['policy', kind, 'process_id'], 'An approval process is required')
    }
    if (patch.modules?.approvals === false && (threeWay || needsApproval(policy.approval))) {
      issue(['policy', kind, threeWay ? 'segregation' : 'approval'], 'Enable the approvals module to configure active approval')
    }
  }
  if (patch.modules?.approvals === true && patch.payment_posting_mode === 'immediate'
    && (needsSeparateActor(patch.policy?.payment) || needsSeparateActor(patch.policy?.salary_payment)
      || needsSeparateActor(patch.policy?.expense_payment))) {
    issue(['payment_posting_mode'], 'Use draft_then_post with a payment policy that requires another actor')
  }
})

/** The sector preset keys: named bundles of settings values (`GET /finance/settings/presets`). */
export const FinanceSettingsPresetKeySchema = z.enum(['services', 'trading', 'contracting', 'import_distribution'])

/**
 * One sector preset: the values it writes and whether the settings already hold all of them. Applying it is
 * `PATCH /finance/settings` with these values and the revision.
 */
export const FinanceSettingsPresetSchema = z.object({
  key: FinanceSettingsPresetKeySchema,
  values: z.object({
    modules: modules.pick({ cheques: true, multi_currency: true }).partial().strict().optional(),
    cheques_postdated: FinanceChequesPostdatedSchema.optional(),
    credit_limit_mode: FinanceCreditLimitModeSchema.optional(),
    credit_open_cheques: FinanceCreditOpenChequesSchema.optional(),
    policy: z.object({
      vendor_bill: z.object({ segregation: z.enum(['off', 'creator_cannot_post']) }).strict(),
    }).strict().optional(),
  }).strict(),
  matches: z.boolean(),
}).strict()

export const FinanceSettingsPresetListSchema = z.object({
  items: z.array(FinanceSettingsPresetSchema),
  total: z.number().int().nonnegative(),
}).strict()

export type FinanceModuleKey = z.infer<typeof FinanceModuleKeySchema>
export type FinanceModules = z.infer<typeof modules>
export type FinanceSections = z.infer<typeof FinanceSectionsSchema>
export type FinanceStatementLockedLines = z.infer<typeof FinanceStatementLockedLinesSchema>
export type FinanceLockedDepreciation = z.infer<typeof FinanceLockedDepreciationSchema>
export type FinanceLockedBillDate = z.infer<typeof FinanceLockedBillDateSchema>
export type FinanceRecurringOnLock = z.infer<typeof FinanceRecurringOnLockSchema>
export type FinanceChequesPostdated = z.infer<typeof FinanceChequesPostdatedSchema>
export type FinanceFxRevaluationMethod = z.infer<typeof FinanceFxRevaluationMethodSchema>
export type FinanceAutoMatchScope = z.infer<typeof FinanceAutoMatchScopeSchema>
export type FinanceFxReversal = z.infer<typeof FinanceFxReversalSchema>
export type FinanceVendorWithholding = z.infer<typeof FinanceVendorWithholdingSchema>
export type FinanceCreditLimitMode = z.infer<typeof FinanceCreditLimitModeSchema>
export type FinanceCreditOpenCheques = z.infer<typeof FinanceCreditOpenChequesSchema>
export type FinancePostingKind = z.infer<typeof FinancePostingKindSchema>
export type FinanceSegregationMode = z.infer<typeof FinanceSegregationModeSchema>
export type FinanceApprovalMode = z.infer<typeof FinanceApprovalModeSchema>
export type FinanceInvoiceDateOnPost = z.infer<typeof FinanceInvoiceDateOnPostSchema>
export type FinancePaymentPostingMode = z.infer<typeof FinancePaymentPostingModeSchema>
export type FinanceBranchPolicy = z.infer<typeof FinanceBranchPolicySchema>
export type FinancePostingPolicy = z.infer<typeof FinancePostingPolicySchema>
export type FinanceCustomerInvoicePolicy = z.infer<typeof FinanceCustomerInvoicePolicySchema>
export type FinancePostingPolicyPatch = z.infer<typeof FinancePostingPolicyPatchSchema>
export type FinanceApprovalSettings = z.infer<typeof FinanceApprovalSettingsSchema>
export type FinanceSettings = z.infer<typeof FinanceSettingsSchema>
export type FinanceSettingsPatch = z.infer<typeof FinanceSettingsPatchSchema>
export type FinanceSettingsPresetKey = z.infer<typeof FinanceSettingsPresetKeySchema>
export type FinanceSettingsPreset = z.infer<typeof FinanceSettingsPresetSchema>
export type FinanceSettingsPresetList = z.infer<typeof FinanceSettingsPresetListSchema>
