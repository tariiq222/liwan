import { z } from 'zod'
import { safeText } from './text'

// The intakes of the Support Desk (odoo-addons/liwan_helpdesk): the doorways an integration key opens tickets through.
// `GET` and `POST /api/v1/helpdesk/intakes` and `PATCH /api/v1/helpdesk/intakes/<id>`; an intake is disabled, never deleted.

export const IntakePrioritySchema = z.enum(['0', '1', '2', '3'])

const IntakeReferenceSchema = z.strictObject({ id: z.number().int().positive(), name: z.string() })

export const IntakeSchema = z.strictObject({
  id: z.number().int().positive(),
  name: z.string(),
  enabled: z.boolean(),
  team: IntakeReferenceSchema.nullable(),
  category: IntakeReferenceSchema.nullable(),
  priority: IntakePrioritySchema.nullable(),
})

export const IntakeListSchema = z.strictObject({
  items: z.array(IntakeSchema),
  total: z.number().int().nonnegative(),
})

export const IntakeCreateSchema = z.strictObject({
  name: safeText(120),
  enabled: z.boolean().optional(),
  team_id: z.number().int().positive().nullable().optional(),
  category_id: z.number().int().positive().nullable().optional(),
  priority: IntakePrioritySchema.nullable().optional(),
})

export const IntakeUpdateSchema = IntakeCreateSchema.partial()

export type IntakePriority = z.infer<typeof IntakePrioritySchema>
export type Intake = z.infer<typeof IntakeSchema>
export type IntakeList = z.infer<typeof IntakeListSchema>
export type IntakeCreate = z.infer<typeof IntakeCreateSchema>
export type IntakeUpdate = z.infer<typeof IntakeUpdateSchema>
