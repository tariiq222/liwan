import { z } from 'zod'
import { HrRefSchema } from './ref'

/**
 * The offboarding area (`/api/v1/hr/offboarding`): a departure registered through the
 * stock hr.departure.wizard plus the clearance checklist, which is an offboarding plan
 * run. The plan and run shapes are onboarding's, so they are re-exported here and never
 * duplicated.
 */
const isoDate = z.iso.date()

export {
  HrActivityPlanCreateSchema,
  HrActivityPlanListSchema,
  HrActivityPlanPatchSchema,
  HrActivityPlanSchema,
  HrPlanRunCreateSchema,
  HrPlanRunDetailSchema,
  HrPlanRunListSchema,
  HrPlanRunSchema,
  HrPlanRunStepSchema,
  HrPlanStepDoneSchema,
  HrPlanStepInputSchema,
  HrPlanStepSchema,
} from './onboarding'

// The clearance of one departure: the offboarding plan run and its progress.
export const HrDepartureClearanceSchema = z.object({
  run_id: z.number().int().positive().nullable(),
  done: z.number().int().nonnegative(),
  total: z.number().int().nonnegative(),
}).strict()

export const HrDepartureSchema = z.object({
  employee: HrRefSchema,
  active: z.boolean(),
  departure_date: isoDate,
  reason: HrRefSchema.nullable(),
  description: z.string(),
  clearance: HrDepartureClearanceSchema,
}).strict()

export const HrDepartureListSchema = z.object({
  items: z.array(HrDepartureSchema),
  total: z.number().int().nonnegative(),
}).strict()

export type HrDepartureClearance = z.infer<typeof HrDepartureClearanceSchema>
export type HrDeparture = z.infer<typeof HrDepartureSchema>
export type HrDepartureList = z.infer<typeof HrDepartureListSchema>
