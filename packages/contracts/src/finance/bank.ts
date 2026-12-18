import { z } from 'zod'
import { FinanceBankRuleBookingSchema, FinanceBankRuleProposalSchema } from './reconcile-models'
import { FinanceAutoMatchScopeSchema } from './settings'
import { currency, day, FinanceRefSchema, id, list, money, text } from './shared'

export const FinanceBankLineSchema = z.object({
  id,
  date: day,
  payment_ref: z.string(),
  partner: FinanceRefSchema.nullable(),
  /** In the currency of the journal (the statement's `currency`). */
  amount: z.number(),
  /** The currency the line was paid in when it is not the journal's, and the amount in it (both null otherwise). */
  foreign_currency: currency.nullable(),
  amount_currency: z.number().nullable(),
  is_reconciled: z.boolean(),
  /**
   * What is still to reconcile of the line, in the line's own sign and in the currency it was paid in: `foreign_currency`
   * when there is one, else the statement's `currency`. It is not in the company currency unless that is the one.
   * Compare it with `amount_residual_line_currency` of the open items, never with their `amount_residual`.
   */
  amount_residual: z.number(),
  /** The rule proposed for the line, waiting for a person to confirm or reject it. */
  proposal: FinanceBankRuleProposalSchema.nullable(),
}).strict()

export const FinanceBankStatementSchema = z.object({
  id,
  name: z.string(),
  date: day.nullable(),
  journal: FinanceRefSchema,
  currency,
  balance_start: z.number(),
  balance_end: z.number(),
  balance_end_real: z.number(),
  lines_count: z.number().int().nonnegative(),
}).strict()

export const FinanceBankStatementDetailSchema = FinanceBankStatementSchema.extend({
  lines: z.array(FinanceBankLineSchema),
}).strict()

export const FinanceBankStatementListSchema = list(FinanceBankStatementSchema)

/** An open journal item a statement line could be matched with; `exact` clears the line to the cent. */
export const FinanceReconcileProposalSchema = z.object({
  id,
  date: day,
  entry: z.string().nullable(),
  label: z.string(),
  partner: FinanceRefSchema.nullable(),
  account: FinanceRefSchema,
  /** The currency of the item, and what is left of it: `amount_residual` in the company currency, `amount_residual_currency` in `currency` (the same figure when that is the company's). Signed like a journal item. */
  currency,
  amount_residual: z.number(),
  amount_residual_currency: z.number(),
  /**
   * What is left of the item in the currency of the line (its `foreign_currency`, else the statement's `currency`), counted
   * as the booking counts it: `amount_residual_currency` when the item is in that currency, else `amount_residual`
   * converted into it at the line's date. Same sign as the item. It is not capped at what is left of the line: what a
   * choice of items settles is the reconcile preview's answer.
   */
  amount_residual_line_currency: z.number(),
  /** The gain (positive) or loss in the company currency of settling the item with the line at the bank's rate; 0 outside a foreign currency or for an item not in the currency of the line. */
  estimated_exchange_difference: z.number(),
  exact: z.boolean(),
}).strict()
export const FinanceReconcileProposalListSchema = list(FinanceReconcileProposalSchema)

const BankLineInputSchema = z.object({
  date: day,
  payment_ref: text.min(1),
  partner_id: id.nullable().optional(),
  amount: money.refine((value) => value !== 0, 'amount must not be zero'),
  /** A line paid in a currency other than the journal's names both: the amount has the sign of `amount`. Needs the multi-currency section. */
  foreign_currency: currency.optional(),
  amount_currency: money.optional(),
}).strict().refine(
  (line) => (line.foreign_currency === undefined) === (line.amount_currency === undefined),
  { message: 'foreign_currency and amount_currency go together', path: ['amount_currency'] },
).refine(
  (line) => line.amount_currency === undefined || (line.amount_currency !== 0 && line.amount_currency > 0 === line.amount > 0),
  { message: 'amount_currency must be nonzero and have the sign of amount', path: ['amount_currency'] },
)

/** POST /bank-statements: the journal must be a bank or cash journal of the current company. */
export const FinanceBankStatementCreateSchema = z.object({
  journal_id: id,
  date: day,
  name: text.min(1).optional(),
  balance_start: money.optional(),
  balance_end_real: money.optional(),
  lines: z.array(BankLineInputSchema).min(1).max(500),
}).strict()

/**
 * POST /bank-statement-lines/{id}/reconcile: items to match, settled in the order sent (an item sent after the line is
 * settled is 422 `invalid` on `move_line_ids`, `details.move_line_id`), and/or what books the rest: an account (not receivable, payable
 * or liquidity) or a reconciliation rule whose lines clear the whole leftover (`reconcile_model_id`, exclusive with `account_id` and `label`).
 * Vendor withholding: an item a bank line may not settle (a bill with a deducted tax, or a non-resident vendor's under
 * `enforce`) is 422 with its `withholding_*` code on `move_line_ids`, `details.move_line_id` naming it; under `enforce`, an
 * account or a rule that books a payable, an expense or a prepayment for a non-resident vendor (the rule line's partner,
 * else the line's) out of money going out is 422 `withholding_bill_first` on `account_id` or `reconcile_model_id`.
 */
export const FinanceBankReconcileSchema = z.object({
  move_line_ids: z.array(id).refine((ids) => new Set(ids).size === ids.length, 'ids must be distinct').optional(),
  account_id: id.nullable().optional(),
  label: text.min(1).optional(),
  reconcile_model_id: id.nullable().optional(),
}).strict().refine(
  (value) => (value.move_line_ids?.length ?? 0) > 0 || value.account_id != null || value.reconcile_model_id != null,
  { message: 'move_line_ids, account_id or reconcile_model_id is required' },
).refine(
  (value) => value.label === undefined || value.account_id != null,
  { message: 'label needs account_id' },
).refine(
  (value) => value.reconcile_model_id == null || (value.account_id == null && value.label === undefined),
  { message: 'reconcile_model_id excludes account_id and label' },
)

/**
 * POST /bank-statement-lines/{id}/reconcile-preview, with a reconcile body: what that reconciliation would book, computed by the
 * booking's own code and written nowhere. The items settle in the order of `move_line_ids`: each is capped at what the ones
 * before it leave of the line. Every figure is in the line's sign: `settled`/`left` in `currency` (the one the line was paid
 * in), `settled_company`/`left_company` in `company_currency`. `left`/`left_company` is what the items leave for an account
 * or a rule: both can be nonzero apart, as when the bank's rate differs from the table's. `balanced` says whether the body,
 * as sent, clears the line, a rule whose lines do not clear the leftover or that has none to book included; the other
 * refusals are the reconcile call's, among them 422 `invalid` on `move_line_ids` with `details.move_line_id` for an item
 * sent after the line is already settled. The preview covers the matching and the leftover only: Odoo's own checks when
 * the entry is posted run at the booking.
 */
export const FinanceBankReconcilePreviewSchema = z.object({
  currency,
  company_currency: currency,
  items: z.array(z.object({
    id,
    /** The item's currency and what stays open of it in that currency, signed like the item. */
    currency,
    settled: z.number(),
    settled_company: z.number(),
    open_residual: z.number(),
    /** The gain (positive) or loss in the company currency the booking records for the item. */
    exchange_difference: z.number(),
  }).strict()),
  left: z.number(),
  left_company: z.number(),
  balanced: z.boolean(),
}).strict()

/** The statement file formats the import reads; a request that names none gets the one the file shows (CSV when it shows none). */
export const FinanceBankImportFormatSchema = z.enum(['csv', 'ofx', 'camt'])

const statementFile = {
  journal_id: id,
  /** The text of the file (at most 2 MiB; CSV at most 5000 rows). */
  content: z.string().min(1),
}

/** How a CSV file is read: banks export their own layouts, so the columns are named by the caller. */
const csvOptions = {
  delimiter: z.enum([',', ';', '\t', '|']).optional(),
  has_header: z.boolean().optional(),
  date_format: z.enum(['YYYY-MM-DD', 'DD/MM/YYYY', 'DD-MM-YYYY', 'MM/DD/YYYY', 'YYYY/MM/DD', 'DD.MM.YYYY']).optional(),
  decimal_separator: z.enum(['.', ',']).optional(),
}

/** A column is named by its header, or by its position when the file has no header. Map `amount`, or `debit` with `credit`. */
export const FinanceBankImportMappingSchema = z.object({
  date: z.union([z.string(), z.number().int().nonnegative()]),
  payment_ref: z.union([z.string(), z.number().int().nonnegative()]),
  amount: z.union([z.string(), z.number().int().nonnegative()]).optional(),
  debit: z.union([z.string(), z.number().int().nonnegative()]).optional(),
  credit: z.union([z.string(), z.number().int().nonnegative()]).optional(),
}).strict()

/**
 * POST /bank-statements/import/preview. An OFX or CAMT file answers with its lines at once; a CSV file without `mapping`
 * answers the header, a sample and the columns it suggests (the CSV options and `mapping` are refused for OFX and CAMT).
 */
export const FinanceBankImportPreviewRequestSchema = z.object({
  ...statementFile, format: FinanceBankImportFormatSchema.optional(), ...csvOptions, mapping: FinanceBankImportMappingSchema.optional(),
}).strict()

const importOptions = {
  name: text.min(1).optional(),
  skip_duplicates: z.boolean().optional(),
}

/** A CSV import: the opening balance plus the lines must be the closing balance, both given by the caller. */
const FinanceBankCsvImportSchema = z.object({
  ...statementFile, format: z.literal('csv').optional(), ...csvOptions, ...importOptions,
  mapping: FinanceBankImportMappingSchema,
  balance_start: money,
  balance_end_real: money,
}).strict()

/** An OFX or CAMT import: the balances the caller omits come from the file (OFX: closing balance, and the journal's last statement for the opening one). */
const FinanceBankFileImportSchema = z.object({
  ...statementFile, format: z.enum(['ofx', 'camt']), ...importOptions,
  balance_start: money.optional(),
  balance_end_real: money.optional(),
}).strict()

/** POST /bank-statements/import. */
export const FinanceBankImportSchema = z.union([FinanceBankCsvImportSchema, FinanceBankFileImportSchema])

/**
 * The answer to an import: the new statement and the lines of locked periods left out of it (`rows` are the file's row
 * numbers). Both are empty and zero unless the company imports the open lines of a file that has locked ones
 * (`statement_locked_lines`); the opening balance of the statement already counts the skipped amounts.
 */
export const FinanceBankImportResultSchema = FinanceBankStatementDetailSchema.extend({
  skipped_locked: z.object({ rows: z.array(z.number().int().positive()), total: z.number() }).strict(),
}).strict()

const importRowErrors = z.array(z.object({ row: z.number().int().positive(), field: z.enum(['date', 'amount']), message: z.string() }).strict())

/** A CSV file read without a mapping. */
export const FinanceBankImportColumnsSchema = z.object({
  format: z.literal('csv'),
  delimiter: z.string(),
  columns: z.array(z.string()),
  sample: z.array(z.array(z.string())),
  suggested_mapping: z.record(z.string(), z.string()),
  row_count: z.number().int().nonnegative(),
}).strict()

export const FinanceBankImportPreviewSchema = z.object({
  format: FinanceBankImportFormatSchema,
  /** CSV only. */
  delimiter: z.string().nullable(),
  columns: z.array(z.string()),
  lines: z.array(z.object({
    row: z.number().int().positive(), date: day, payment_ref: z.string(), amount: z.number(),
    /** The journal already holds this line (same day, amount and reference, or the bank's own transaction id). */
    duplicate: z.boolean(),
  }).strict()),
  errors: importRowErrors,
  /** The balances of the lines that would be created, as far as the file lets us know them (always null for CSV). */
  balance_start: money.nullable(),
  balance_end_real: money.nullable(),
  summary: z.object({
    lines: z.number().int().nonnegative(), duplicates: z.number().int().nonnegative(), total: z.number(),
    date_from: day.nullable(), date_to: day.nullable(),
  }).strict(),
}).strict()

/** The answer to a preview without a mapping: the columns of a CSV file, or the lines of an OFX or CAMT one. */
export const FinanceBankImportReadSchema = z.union([FinanceBankImportColumnsSchema, FinanceBankImportPreviewSchema])

/** PATCH /bank-statements/{id}: correct the name and the balances. */
export const FinanceBankStatementPatchSchema = z.object({
  name: text.min(1).optional(),
  balance_start: money.optional(),
  balance_end_real: money.optional(),
}).strict().refine(body => Object.keys(body).length > 0, 'no fields to update')

/** POST /bank-statements/{id}/auto-reconcile: without `apply` it only reports what it would do. */

export const FinanceBankAutoReconcileSchema = z.object({
  applied: z.boolean(),
  /** The company's `auto_match_scope`; `proposed` is always empty under `certain_only`. */
  scope: FinanceAutoMatchScopeSchema,
  matched: z.array(z.object({ line_id: id, move_line_id: id, entry: z.string() }).strict()),
  /** Lines a rule fits and clears; `proposal_id` is null until `apply` writes the proposal. */
  proposed: z.array(FinanceBankRuleBookingSchema.extend({ line_id: id, proposal_id: id.nullable() }).strict()),
  /** Lines left to a person: several candidates, none, a rule that does not clear the line (`rule_unbalanced`), or refused (`failed`, with `message`: a locked period, a vendor withholding refusal of the item or of the rule's lines, or the matching time of the request ran out, so apply again). A line not reached in time that already has a pending proposal keeps it and is not listed. Two runs that apply at once: the later one is 409 `conflict`. */
  review: z.array(z.object({
    line_id: id,
    reason: z.enum(['ambiguous', 'no_match', 'rule_unbalanced', 'failed']),
    candidates: z.array(id),
    message: z.string().optional(),
    /** The code of the refusal of a `failed` line when it has one: a `withholding_*` code says vendor withholding refused the item or the rule's lines, so running again changes nothing. */
    code: z.string().optional(),
  }).strict()),
}).strict()

export type FinanceBankLine = z.infer<typeof FinanceBankLineSchema>
export type FinanceBankStatement = z.infer<typeof FinanceBankStatementSchema>
export type FinanceBankStatementDetail = z.infer<typeof FinanceBankStatementDetailSchema>
export type FinanceReconcileProposal = z.infer<typeof FinanceReconcileProposalSchema>
export type FinanceBankStatementCreate = z.infer<typeof FinanceBankStatementCreateSchema>
export type FinanceBankReconcile = z.infer<typeof FinanceBankReconcileSchema>
export type FinanceBankReconcilePreview = z.infer<typeof FinanceBankReconcilePreviewSchema>
export type FinanceBankImportMapping = z.infer<typeof FinanceBankImportMappingSchema>
export type FinanceBankStatementPatch = z.infer<typeof FinanceBankStatementPatchSchema>
export type FinanceBankImport = z.infer<typeof FinanceBankImportSchema>
export type FinanceBankImportResult = z.infer<typeof FinanceBankImportResultSchema>
export type FinanceBankImportPreview = z.infer<typeof FinanceBankImportPreviewSchema>
export type FinanceBankImportFormat = z.infer<typeof FinanceBankImportFormatSchema>
export type FinanceBankImportRead = z.infer<typeof FinanceBankImportReadSchema>
export type FinanceBankImportColumns = z.infer<typeof FinanceBankImportColumnsSchema>
/** POST /bank-statements/{id}/proposals/confirm: the lines booked, and each proposal that was refused with the code of the refusal (`time_spent` for the remaining proposals whose rules run patterns, once the matching time of the request is spent: they stay pending and the others still confirm). */
export const FinanceBankProposalsBatchConfirmResultSchema = z.object({
  confirmed: z.array(FinanceBankLineSchema),
  failed: z.array(z.object({ proposal_id: id, line_id: id, code: z.string(), message: z.string() }).strict()),
}).strict()

export type FinanceBankProposalsBatchConfirmResult = z.infer<typeof FinanceBankProposalsBatchConfirmResultSchema>
export type FinanceBankAutoReconcile = z.infer<typeof FinanceBankAutoReconcileSchema>
