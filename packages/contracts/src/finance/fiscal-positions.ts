import { z } from 'zod'
import { FinanceRefSchema, id, list, PATCH_MESSAGE, revision, text } from './shared'

export const FinancePurchaseNatureSchema = z.enum(['goods', 'service', 'customs_vat'])

export const FinanceFiscalPositionErrorReasonSchema = z.enum([
  'protected_position',
  'shared_tax_mapping',
  'position_in_use',
  'invalid_tax_mapping',
  'purchase_nature_required',
  'import_tax_mismatch',
  'tax_setup_missing',
  'fiscal_position_changed',
])

export const FinanceFiscalPositionMappingSchema = z.object({
  source: FinanceRefSchema,
  destination: FinanceRefSchema,
  protected: z.boolean(),
}).strict()

export const FinanceFiscalPositionSchema = z.object({
  id,
  name: z.string(),
  active: z.boolean(),
  company: FinanceRefSchema,
  auto_apply: z.boolean(),
  protected: z.boolean(),
  revision,
}).strict()

export const FinanceFiscalPositionDetailSchema = FinanceFiscalPositionSchema.extend({
  mappings: z.array(FinanceFiscalPositionMappingSchema),
  member_taxes: z.array(FinanceRefSchema),
}).strict()

export const FinanceFiscalPositionListSchema = list(FinanceFiscalPositionSchema)

export const FinanceFiscalPositionMappingInputSchema = z.object({
  source_tax_id: id,
  destination_tax_id: id,
}).strict()

export const FinanceFiscalPositionCreateSchema = z.object({
  name: text.trim().min(1),
  mappings: z.array(FinanceFiscalPositionMappingInputSchema),
}).strict()

export const FinanceFiscalPositionPatchSchema = z.object({
  revision,
  name: text.trim().min(1).optional(),
  mappings: z.array(FinanceFiscalPositionMappingInputSchema).optional(),
}).strict().refine(body => body.name !== undefined || body.mappings !== undefined, PATCH_MESSAGE)

export const FinanceFiscalPositionTransitionSchema = z.object({
  revision,
}).strict()

export type FinancePurchaseNature = z.infer<typeof FinancePurchaseNatureSchema>
export type FinanceFiscalPositionErrorReason = z.infer<typeof FinanceFiscalPositionErrorReasonSchema>
export type FinanceFiscalPositionMapping = z.infer<typeof FinanceFiscalPositionMappingSchema>
export type FinanceFiscalPosition = z.infer<typeof FinanceFiscalPositionSchema>
export type FinanceFiscalPositionDetail = z.infer<typeof FinanceFiscalPositionDetailSchema>
export type FinanceFiscalPositionList = z.infer<typeof FinanceFiscalPositionListSchema>
export type FinanceFiscalPositionMappingInput = z.infer<typeof FinanceFiscalPositionMappingInputSchema>
export type FinanceFiscalPositionCreate = z.infer<typeof FinanceFiscalPositionCreateSchema>
export type FinanceFiscalPositionPatch = z.infer<typeof FinanceFiscalPositionPatchSchema>
export type FinanceFiscalPositionTransition = z.infer<typeof FinanceFiscalPositionTransitionSchema>
