import { z } from 'zod'
import { InventoryFinanceSettingsShape } from './finance'
import { listOf } from './shared'

// liwan.inventory.settings: one tenant singleton. Field for field with odoo-addons/liwan_inventory/serializers.

/** Whether a move may take a storable product below zero in an internal location. Turning `block` on is refused while a negative quant exists. */
export const InventoryNegativeStockSchema = z.enum(['allow', 'block'])

export const InventorySettingsSchema = z.object({
  negative_stock: InventoryNegativeStockSchema,
  revision: z.number().int().positive(),
  // Whether this session may change the settings: the capability, in the working and the root company.
  can_manage: z.boolean(),
  // Added by the `liwan_inventory_finance` bridge; absent while the tenant has no Finance (R8, R10).
  valuation: InventoryFinanceSettingsShape.valuation.optional(),
  cost_method: InventoryFinanceSettingsShape.cost_method.optional(),
  can_manage_valuation: InventoryFinanceSettingsShape.can_manage_valuation.optional(),
}).strict()

export const InventorySettingsPatchSchema = z.object({
  negative_stock: InventoryNegativeStockSchema.optional(),
  valuation: InventoryFinanceSettingsShape.valuation.optional(),
  cost_method: InventoryFinanceSettingsShape.cost_method.optional(),
  revision: z.number().int().positive(),
}).strict().refine(patch => Object.keys(patch).some(key => key !== 'revision'), { message: 'nothing to change' })

/** The sector preset keys: named bundles of settings values (`GET /inventory/settings/presets`). */
export const InventoryPresetKeySchema = z.enum(['services', 'trading', 'contracting', 'import_distribution'])

/** One sector preset: the values it writes and whether the settings already hold all of them. Applying it is `PATCH /inventory/settings`. */
export const InventorySettingsPresetSchema = z.object({
  key: InventoryPresetKeySchema,
  values: z.object({
    negative_stock: InventoryNegativeStockSchema,
    valuation: InventoryFinanceSettingsShape.valuation.optional(),
    cost_method: InventoryFinanceSettingsShape.cost_method.optional(),
  }).strict(),
  matches: z.boolean(),
}).strict()

export const InventorySettingsPresetListSchema = listOf(InventorySettingsPresetSchema)

export type InventoryNegativeStock = z.infer<typeof InventoryNegativeStockSchema>
export type InventorySettings = z.infer<typeof InventorySettingsSchema>
export type InventorySettingsPatch = z.infer<typeof InventorySettingsPatchSchema>
export type InventoryPresetKey = z.infer<typeof InventoryPresetKeySchema>
export type InventorySettingsPreset = z.infer<typeof InventorySettingsPresetSchema>
export type InventorySettingsPresetList = z.infer<typeof InventorySettingsPresetListSchema>
