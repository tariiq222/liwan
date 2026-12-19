import { z } from 'zod'
import { Id, INVENTORY_LIMITS, listOf, Ref } from './shared'

/** What a location is for. Staff create and edit `internal` ones only; the rest are read-only. */
export const InventoryLocationUsageSchema = z.enum(['internal', 'view', 'supplier', 'customer', 'inventory', 'production', 'transit'])

export const InventoryLocationSchema = z.object({
  id: Id,
  name: z.string().min(1),
  complete_name: z.string().min(1),
  usage: InventoryLocationUsageSchema,
  parent: Ref.nullable(),
  warehouse: Ref.nullable(),
  company: Ref.nullable(),
  active: z.boolean(),
}).strict()

export const InventoryLocationListSchema = listOf(InventoryLocationSchema)

const LocationName = z.string().trim().min(1).max(INVENTORY_LIMITS.name)

/** A new internal location under an existing one. */
export const InventoryLocationCreateSchema = z.object({
  name: LocationName,
  parent_id: Id,
}).strict()

export const InventoryLocationPatchSchema = z.object({
  name: LocationName.optional(),
  parent_id: Id.optional(),
}).strict().refine(patch => Object.keys(patch).length > 0, { message: 'nothing to change' })

/** Archiving and restoring a location take no body. */
export const InventoryLocationArchiveSchema = z.object({}).strict()

export type InventoryLocationUsage = z.infer<typeof InventoryLocationUsageSchema>
export type InventoryLocation = z.infer<typeof InventoryLocationSchema>
export type InventoryLocationList = z.infer<typeof InventoryLocationListSchema>
export type InventoryLocationCreate = z.infer<typeof InventoryLocationCreateSchema>
export type InventoryLocationPatch = z.infer<typeof InventoryLocationPatchSchema>
export type InventoryLocationArchive = z.infer<typeof InventoryLocationArchiveSchema>
