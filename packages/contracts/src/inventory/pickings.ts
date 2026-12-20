import { z } from 'zod'
import { Id, INVENTORY_LIMITS, listOf, PositiveQuantity, Ref } from './shared'

// Pickings: the engine behind receipts, deliveries and internal transfers. Staff create internal ones only;
// receipts and deliveries come from the applications that own them and are read, confirmed, reserved,
// validated and cancelled here.

export const InventoryPickingKindSchema = z.enum(['receipt', 'delivery', 'internal'])

export const InventoryPickingStateSchema = z.enum(['draft', 'waiting', 'confirmed', 'assigned', 'done', 'cancelled'])

/** The document a picking came from, named by the application that owns it; null for a hand-made one. */
export const InventoryPickingSourceSchema = z.object({
  kind: z.string().min(1),
  id: Id,
  name: z.string(),
}).strict()

const PickingHead = {
  id: Id,
  name: z.string().min(1),
  kind: InventoryPickingKindSchema,
  state: InventoryPickingStateSchema,
  scheduled_date: z.string().nullable(),
  source_location: Ref,
  destination_location: Ref,
  warehouse: Ref.nullable(),
  partner: Ref.nullable(),
  source: InventoryPickingSourceSchema.nullable(),
}

export const InventoryPickingSchema = z.object(PickingHead).strict()

export const InventoryPickingListSchema = listOf(InventoryPickingSchema)

/** A line as saved: what was asked for, what is reserved and what was done. */
export const InventoryPickingLineSchema = z.object({
  id: Id,
  product: Ref,
  unit: z.string().nullable(),
  demand: z.number(),
  reserved: z.number(),
  done: z.number(),
}).strict()

/** What the caller may do with the picking now; the record page shows exactly these. */
export const InventoryPickingActionsSchema = z.object({
  edit: z.boolean(),
  confirm: z.boolean(),
  reserve: z.boolean(),
  validate: z.boolean(),
  cancel: z.boolean(),
}).strict()

export const InventoryPickingDetailSchema = z.object({
  ...PickingHead,
  note: z.string().nullable(),
  // The picking this one is the backorder of, when a partial validation left a remainder.
  backorder_of: Ref.nullable(),
  lines: z.array(InventoryPickingLineSchema),
  actions: InventoryPickingActionsSchema,
}).strict()

const Note = z.string().max(INVENTORY_LIMITS.note).nullable()
const ScheduledDate = z.string().min(1).nullable()

export const InventoryPickingLineInputSchema = z.object({
  product_id: Id,
  quantity: PositiveQuantity,
}).strict()

const LineInputs = z.array(InventoryPickingLineInputSchema).min(1).max(INVENTORY_LIMITS.pickingLines)

/** A new internal transfer, saved as a draft. */
export const InventoryPickingCreateSchema = z.object({
  source_location_id: Id,
  destination_location_id: Id,
  scheduled_date: ScheduledDate.optional(),
  note: Note.optional(),
  lines: LineInputs,
}).strict()

/** An edit of a draft: `lines`, when sent, replaces all the lines. */
export const InventoryPickingPatchSchema = z.object({
  source_location_id: Id.optional(),
  destination_location_id: Id.optional(),
  scheduled_date: ScheduledDate.optional(),
  note: Note.optional(),
  lines: LineInputs.optional(),
}).strict().refine(patch => Object.keys(patch).length > 0, { message: 'nothing to change' })

/** The quantity actually done on one line of the picking being validated. */
export const InventoryPickingDoneLineSchema = z.object({
  line_id: Id,
  quantity: z.number().min(0).max(INVENTORY_LIMITS.quantity),
}).strict()

/**
 * `POST /inventory/pickings/{id}/validate`. Without `lines` every line is done as reserved; with them, a line
 * done for less than its demand leaves a backorder for the rest.
 */
export const InventoryPickingValidateSchema = z.object({
  lines: z.array(InventoryPickingDoneLineSchema).min(1).max(INVENTORY_LIMITS.pickingLines).optional(),
}).strict()

export type InventoryPickingKind = z.infer<typeof InventoryPickingKindSchema>
export type InventoryPickingState = z.infer<typeof InventoryPickingStateSchema>
export type InventoryPickingSource = z.infer<typeof InventoryPickingSourceSchema>
export type InventoryPicking = z.infer<typeof InventoryPickingSchema>
export type InventoryPickingList = z.infer<typeof InventoryPickingListSchema>
export type InventoryPickingLine = z.infer<typeof InventoryPickingLineSchema>
export type InventoryPickingActions = z.infer<typeof InventoryPickingActionsSchema>
export type InventoryPickingDetail = z.infer<typeof InventoryPickingDetailSchema>
export type InventoryPickingLineInput = z.infer<typeof InventoryPickingLineInputSchema>
export type InventoryPickingCreate = z.infer<typeof InventoryPickingCreateSchema>
export type InventoryPickingPatch = z.infer<typeof InventoryPickingPatchSchema>
export type InventoryPickingDoneLine = z.infer<typeof InventoryPickingDoneLineSchema>
export type InventoryPickingValidate = z.infer<typeof InventoryPickingValidateSchema>
