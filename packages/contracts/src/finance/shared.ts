import { z } from 'zod'

export const id = z.number().int().positive()
export const revision = z.number().int().nonnegative()
export const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
export const currency = z.string().min(1)

export const FinanceRefSchema = z.object({ id, name: z.string() }).strict()

export const list = <T extends z.ZodType>(item: T) =>
  z.object({ items: z.array(item), total: z.number().int().nonnegative() }).strict()

// Request bodies: money is a plain JSON number, never a string.
const MAX_TEXT = 255
// Odoo money columns overflow beyond this; the server answers 422 for a larger number.
export const MAX_NUMBER = 1e12
export const money = z.number().gt(-MAX_NUMBER).lt(MAX_NUMBER)
export const text = z.string().max(MAX_TEXT)
export const requirePatchField = (value: object) => Object.keys(value).length > 0
export const PATCH_MESSAGE = { message: 'At least one field is required' }

export const financeApprovalBlockReasons = [
  'approval_required', 'approval_frozen', 'approval_stale', 'segregation_violation',
  'approved_invoice_too_old', 'payment_intent_stale',
] as const

export const financeTaxBlockReasons = [
  'purchase_nature_required', 'import_tax_mismatch', 'tax_setup_missing', 'fiscal_position_changed',
  'invalid_tax_mapping',
] as const

/**
 * The refusals of a settlement under vendor withholding, each with its own remedy:
 * - `withholding_required`: a service line of a non-resident vendor's bill carries no withholding tax (add it to the bill);
 * - `withholding_bill_first`: money to a non-resident vendor with no bill, an advance, a refund beyond the open credit or
 *   an entry booked by hand on the payable (register the vendor bill first);
 * - `withholding_registration_required`: a bill with a deducted tax settled by anything but a payment registered
 *   against it, such as a bank line or a plain payment (register a payment on the bill);
 * - `withholding_payment_reallocation`: a payment that carries withholding set against what it was not registered for
 *   (cancel it and register it again against the bills);
 * - `withholding_setup_missing`: the company lacks what the bills' withholding taxes need (`details.setup`);
 * - `withholding_split_required`: a partial payment of several bills with a deducted tax (register bill by bill, or pay
 *   `details.full_amount` together).
 */
export const financeWithholdingSettlementReasons = [
  'withholding_required', 'withholding_bill_first', 'withholding_registration_required',
  'withholding_payment_reallocation', 'withholding_setup_missing', 'withholding_split_required',
] as const

/** Vendor withholding: a wrong selection on a line, and the refusals of a settlement. */
export const financeWithholdingBlockReasons = [
  'withholding_duplicate', 'withholding_mixed', 'withholding_tax_invalid', 'withholding_not_service',
  ...financeWithholdingSettlementReasons,
] as const

/** What the setup a withholding settlement needs lacks (`withholding_setup_missing`). */
export const FinanceWithholdingSetupProblemSchema = z.enum(['tax_active', 'withholding_sequence_id', 'tax_cash_basis_journal_id'])

/**
 * The `details` of every withholding settlement refusal, as the error of a route and as a preview blocker: the bills it
 * concerns, the uncovered line indexes per bill (`withholding_required`), the missing setup (`withholding_setup_missing`),
 * the amount that pays the bills in full together (`withholding_split_required`, else null) and the non-resident
 * vendors a journal entry typed by hand names that the caller can read (`withholding_bill_first`, else empty).
 */
export const FinanceWithholdingRefusalDetailsSchema = z.object({
  invoice_ids: z.array(id),
  lines: z.record(z.string().regex(/^\d+$/), z.array(z.number().int().nonnegative())),
  setup: z.array(FinanceWithholdingSetupProblemSchema),
  full_amount: z.number().nullable(),
  partner_ids: z.array(id),
}).strict()

/**
 * Why an action a record's state and the caller's role offer is refused right now. Each is the `code` of the refusal the
 * action's route answers with, so the explanation next to a disabled button and the error after a forced call agree.
 */
export const FinanceActionBlockReasonSchema = z.enum([
  'tenant_read_only', 'tenant_suspended', 'feature_not_included', 'module_disabled', 'period_locked',
  'has_payments', 'has_reconciliations', 'zatca_not_onboarded', 'has_posted_depreciation',
  'cheque_bounced', 'cheque_in_deposit', 'cheque_already_cleared', 'cheque_number_missing',
  'cheque_not_mature', 'deposit_has_bounced_cheques', 'deposit_already_cleared', 'empty_deposit',
  'parent_journal',
  'customer_email_missing', 'zatca_pending', 'mail_waiting',
  ...financeApprovalBlockReasons,
  ...financeTaxBlockReasons,
  ...financeWithholdingBlockReasons,
])

/**
 * What a finance record offers the caller, decided by the server from its state, the caller's capability, the tenant's
 * write entitlement and the facts that refuse it: `allowed_actions` can be run now, `blocked_actions` are offered but
 * refused for `reason` (show the button disabled with the explanation). An action in neither is not offered.
 */
export const financeActions = <T extends z.ZodType>(action: T) => ({
  allowed_actions: z.array(action),
  blocked_actions: z.array(z.object({ action, reason: FinanceActionBlockReasonSchema }).strict()),
})
