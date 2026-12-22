import { z } from 'zod'
import { IntegrationEventTypeNameSchema } from './events'

/** One event type the company may subscribe an endpoint to: its name and the addon that registered it (the grouping of the endpoint form). */
export const IntegrationEventTypeSchema = z.object({
  type: IntegrationEventTypeNameSchema,
  owner: z.string().min(1),
}).strict()

/** `GET /api/v1/integrations/event-types`: the registered types whose owning feature is open for the company. */
export const IntegrationEventTypeListSchema = z.object({
  items: z.array(IntegrationEventTypeSchema),
  total: z.number().int().nonnegative(),
}).strict()

export type IntegrationEventType = z.infer<typeof IntegrationEventTypeSchema>
export type IntegrationEventTypeList = z.infer<typeof IntegrationEventTypeListSchema>
