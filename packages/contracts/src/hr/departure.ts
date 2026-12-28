import { z } from 'zod'
import { HrRefSchema } from './ref'

/** Base HR departure fields; offboarding owns the separate clearance record. */
export const HrEmployeeDepartureSchema = z.object({
  employee: HrRefSchema,
  active: z.boolean(),
  departure_date: z.iso.date().nullable(),
  reason: HrRefSchema.nullable(),
  description: z.string().nullable(),
}).strict()

export const HrDepartureReasonListSchema = z.object({
  items: z.array(HrRefSchema),
  total: z.number().int().nonnegative(),
}).strict()

export const HrDepartureCreateSchema = z.object({
  departure_date: z.iso.date(),
  departure_reason_id: z.number().int().positive(),
  description: z.string().optional(),
  set_contract_end: z.boolean().optional(),
}).strict()

export const HrDeparturePatchSchema = z.object({
  departure_date: z.iso.date().optional(),
  departure_reason_id: z.number().int().positive().optional(),
  description: z.string().optional(),
}).strict().refine(value => Object.keys(value).length > 0, { message: 'At least one field is required' })

export type HrEmployeeDeparture = z.infer<typeof HrEmployeeDepartureSchema>
export type HrDepartureReasonList = z.infer<typeof HrDepartureReasonListSchema>
export type HrDepartureCreate = z.infer<typeof HrDepartureCreateSchema>
export type HrDeparturePatch = z.infer<typeof HrDeparturePatchSchema>
