import { z } from 'zod'
import { FinanceRefSchema, id, list, PATCH_MESSAGE, requirePatchField, text } from './shared'

export const FinancePartnerSchema = z.object({
  id,
  name: z.string(),
  vat: z.string(),
  company_registry: z.string(),
  street: z.string(),
  city: z.string(),
  state: FinanceRefSchema.nullable(),
  country: FinanceRefSchema.nullable(),
  is_company: z.boolean(),
  customer: z.boolean(),
  vendor: z.boolean(),
  active: z.boolean(),
}).strict()

export const FinancePartnerDetailSchema = FinancePartnerSchema.extend({
  /** Declared non-resident for tax (the commercial party's fact; a contact shows its party's and is edited there). */
  non_resident: z.boolean(),
  /** Company-scoped manual fiscal position override; null for automatic detection or when caller cannot read taxes. */
  fiscal_position_override: FinanceRefSchema.nullable(),
  /** Effective fiscal position resolved by Odoo for this partner in the current company; null when none or unreadable. */
  effective_fiscal_position: FinanceRefSchema.nullable(),
}).strict()

export const FinancePartnerListSchema = list(FinancePartnerSchema)

export const FinancePartnerCreateSchema = z.object({
  // The customers service writes the name and accepts at most 200 characters.
  name: text.trim().min(1).max(200),
  vat: text.optional(),
  company_registry: text.optional(),
  street: text.optional(),
  city: text.optional(),
  state_id: id.nullable().optional(),
  country_id: id.nullable().optional(),
  is_company: z.boolean().optional(),
  customer: z.boolean().optional(),
  vendor: z.boolean().optional(),
  /** Declare the commercial party non-resident for tax; a shared party also needs the right in the root company. */
  non_resident: z.boolean().optional(),
  /** Manual company-scoped fiscal position override; null clears to automatic detection. Requires `finance.taxes.manage`. */
  fiscal_position_id: id.nullable().optional(),
}).strict()

export const FinancePartnerPatchSchema = FinancePartnerCreateSchema.partial().strict()
  .refine(requirePatchField, PATCH_MESSAGE)

export type FinancePartner = z.infer<typeof FinancePartnerSchema>
export type FinancePartnerDetail = z.infer<typeof FinancePartnerDetailSchema>
export type FinancePartnerList = z.infer<typeof FinancePartnerListSchema>
export type FinancePartnerCreate = z.infer<typeof FinancePartnerCreateSchema>
export type FinancePartnerPatch = z.infer<typeof FinancePartnerPatchSchema>

/** A bank account of a customer or vendor: the sanitized number (an IBAN for Saudi banks) and its bank. */
export const FinancePartnerBankSchema = z.object({
  id,
  acc_number: z.string(),
  holder_name: z.string(),
  bank_name: z.string(),
  bic: z.string(),
  active: z.boolean(),
}).strict()

export const FinancePartnerBankListSchema = list(FinancePartnerBankSchema)

export const FinancePartnerBankCreateSchema = z.object({
  acc_number: text.trim().min(1).max(34),
  holder_name: text.optional(),
  bank_name: text.optional(),
  bic: text.optional(),
}).strict()

export const FinancePartnerBankPatchSchema = FinancePartnerBankCreateSchema.partial().strict()
  .refine(requirePatchField, PATCH_MESSAGE)

export type FinancePartnerBank = z.infer<typeof FinancePartnerBankSchema>
export type FinancePartnerBankList = z.infer<typeof FinancePartnerBankListSchema>
export type FinancePartnerBankCreate = z.infer<typeof FinancePartnerBankCreateSchema>
export type FinancePartnerBankPatch = z.infer<typeof FinancePartnerBankPatchSchema>
