import { z } from 'zod'
import { serviceComponentSchema, serviceStateSchema } from '../../commercial/service-health.js'
import { platformInstantSchema } from './common.js'

export const platformHealthInputSchema = z.strictObject({})
export type PlatformHealthInput = z.infer<typeof platformHealthInputSchema>

/**
 * The reasons a component reports, by the fixed keys its writers use: an adapter's `available` and `code` (an error code or class
 * name, never a message), the scheduler's `ticks`, `last_billing_at` and the names of its failed jobs. Any other key a row holds is dropped.
 */
export const platformHealthDetailSchema = z.strictObject({
  available: z.boolean().optional(),
  code: z.string().max(40).optional(),
  ticks: z.int().nonnegative().optional(),
  last_billing_at: platformInstantSchema.nullable().optional(),
  failed_jobs: z.array(z.string().max(64)).max(50).optional(),
})
export type PlatformHealthDetail = z.infer<typeof platformHealthDetailSchema>

export const platformHealthComponentSchema = z.strictObject({
  component: serviceComponentSchema, state: serviceStateSchema,
  since: platformInstantSchema.nullable(), last_beat_at: platformInstantSchema.nullable(), detail: platformHealthDetailSchema.nullable(),
})
export type PlatformHealthComponent = z.infer<typeof platformHealthComponentSchema>

export const platformHealthCountersSchema = z.strictObject({
  workspaces: z.int().nonnegative(), active_workspaces: z.int().nonnegative(),
  pending_operations: z.int().nonnegative(), failed_operations: z.int().nonnegative(), last_health_at: platformInstantSchema.nullable(),
})

export const platformHealthSchema = z.strictObject({ components: z.array(platformHealthComponentSchema).max(serviceComponentSchema.options.length), counters: platformHealthCountersSchema })
export type PlatformHealth = z.infer<typeof platformHealthSchema>
