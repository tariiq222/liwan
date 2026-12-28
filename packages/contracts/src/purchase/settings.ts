import { z } from 'zod'
import { PurchaseCurrencySchema } from './orders'

// liwan_purchase settings: the tenant singleton behind GET/PATCH /purchase/settings. Field for field with
// odoo-addons/liwan_purchase/serializers; the bridges that follow (bills, matching) add their keys through the
// settings hooks of the addon.

const Id = z.number().int().positive()

/** When a confirmed order needs approval: never, always, or only above `order_threshold`. */
export const PurchaseOrderApprovalModeSchema = z.enum(['off', 'always', 'above_threshold'])
/** How goods are received: by hand on the order. Receiving into stock is added with the stock-valuation work. */
export const PurchaseReceiptModeSchema = z.enum(['manual'])
export const PurchasePresetKeySchema = z.enum(['services', 'trading', 'contracting', 'import_distribution'])

const CompanyRefSchema = z.object({ id: Id, name: z.string() }).strict()

/** A company whose orders cannot be approved: it has no published process, or nobody may decide one of its stages. */
export const PurchaseBlockedCompanySchema = CompanyRefSchema.extend({ reason: z.enum(['no_process', 'no_approver']) }).strict()

/** `details` of the 422 `approval_process_missing` a settings write answers: the companies that need a published process first. */
export const PurchaseProcessMissingDetailsSchema = z.object({ companies: z.array(CompanyRefSchema).min(1) }).strict()

/** The approval process the gate uses: the published `purchase_order` process of the company, and whether it can decide now. */
export const PurchaseSettingsApprovalSchema = z.object({
  process: z.object({ id: Id, name: z.string() }).strict().nullable(),
  ready: z.boolean(),
  // The root company and its active branches that are not read-only; null unless this session manages the settings in all of them, which
  // switching approval on needs.
  blocked_companies: z.array(PurchaseBlockedCompanySchema).nullable(),
}).strict()

export const PurchaseSettingsSchema = z.object({
  order_approval: PurchaseOrderApprovalModeSchema,
  // In the root company currency (`currency`); an order above it needs approval under `above_threshold`.
  order_threshold: z.number().nonnegative(),
  currency: PurchaseCurrencySchema,
  receipt_mode: PurchaseReceiptModeSchema,
  // Read only: the mode in force, which can differ from the chosen one when its engine is missing.
  receipt_mode_effective: PurchaseReceiptModeSchema,
  approval: PurchaseSettingsApprovalSchema,
  revision: z.number().int().positive(),
  // Whether this session may change the settings: the capability, in the root company.
  can_manage: z.boolean(),
}).strict()

export const PurchaseSettingsPatchSchema = z.object({
  order_approval: PurchaseOrderApprovalModeSchema.optional(),
  order_threshold: z.number().nonnegative().optional(),
  receipt_mode: PurchaseReceiptModeSchema.optional(),
  revision: z.number().int().positive(),
}).strict().refine(patch => Object.keys(patch).some(key => key !== 'revision'), { message: 'nothing to change' })

/**
 * One sector preset: the values it writes and whether the settings already hold them. A preset never writes the
 * approval policy. Applying it is `PATCH /purchase/settings` with these values and the revision.
 */
export const PurchaseSettingsPresetSchema = z.object({
  key: PurchasePresetKeySchema,
  values: z.object({ receipt_mode: PurchaseReceiptModeSchema.optional() }).strict(),
  matches: z.boolean(),
}).strict()

export const PurchaseSettingsPresetListSchema = z.object({
  items: z.array(PurchaseSettingsPresetSchema),
  total: z.number().int().nonnegative(),
}).strict()

export type PurchaseOrderApprovalMode = z.infer<typeof PurchaseOrderApprovalModeSchema>
export type PurchaseReceiptMode = z.infer<typeof PurchaseReceiptModeSchema>
export type PurchasePresetKey = z.infer<typeof PurchasePresetKeySchema>
export type PurchaseBlockedCompany = z.infer<typeof PurchaseBlockedCompanySchema>
export type PurchaseSettingsApproval = z.infer<typeof PurchaseSettingsApprovalSchema>
export type PurchaseSettings = z.infer<typeof PurchaseSettingsSchema>
export type PurchaseSettingsPatch = z.infer<typeof PurchaseSettingsPatchSchema>
export type PurchaseSettingsPreset = z.infer<typeof PurchaseSettingsPresetSchema>
export type PurchaseSettingsPresetList = z.infer<typeof PurchaseSettingsPresetListSchema>
