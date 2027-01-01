import { z } from 'zod'
import { operationListStatusSchema } from '../../index.js'
import { platformInstantSchema, platformListSchema, platformPageInputSchema } from './common.js'

export const platformOperationListInputSchema = platformPageInputSchema.extend({ workspace_id: z.uuid().optional(), status: operationListStatusSchema.optional() })
export type PlatformOperationListInput = z.infer<typeof platformOperationListInputSchema>

/** The legacy queue and the shared jobs together; `source` says which one an operation comes from. */
export const platformOperationSourceSchema = z.enum(['legacy', 'shared'])
export const platformOperationDetailInputSchema = z.strictObject({ source: platformOperationSourceSchema })
export type PlatformOperationDetailInput = z.infer<typeof platformOperationDetailInputSchema>

export const platformOperationSchema = z.strictObject({
  id: z.uuid(), workspace_id: z.uuid(), workspace_name: z.string().nullable(), customer_id: z.uuid().nullable(),
  type: z.string(), status: z.enum(['queued', 'running', 'succeeded', 'verified', 'failed', 'needs_intervention']), stage: z.string(),
  request_id: z.uuid(), reason: z.string().max(1000), source: platformOperationSourceSchema,
  created_at: platformInstantSchema, updated_at: platformInstantSchema.nullable(), last_event_at: platformInstantSchema.nullable(),
})
export type PlatformOperation = z.infer<typeof platformOperationSchema>

export const platformOperationListSchema = platformListSchema(platformOperationSchema)
export type PlatformOperationList = z.infer<typeof platformOperationListSchema>

/** The state of an operator's request on a shared job; the request's error text can carry paths and is never returned. */
const requestStateSchema = <S extends readonly [string, ...string[]]>(states: S) => z.strictObject({ state: z.enum(states), requested_at: platformInstantSchema })

export const platformOperationDetailSchema = platformOperationSchema.extend({
  events: z.array(z.strictObject({ stage: z.string(), status: z.string(), at: platformInstantSchema })),
  abandonment: requestStateSchema(['pending', 'abandoned', 'effect_present', 'failed']).nullable(),
  recovery: requestStateSchema(['pending', 'verified', 'still_needs_intervention', 'failed', 'requeued', 'cleaned', 'not_applied']).nullable(),
  /** The publication of a verified shared restore: its status and code only, never the host. */
  publication: z.strictObject({ status: z.enum(['not_requested', 'queued', 'published', 'needs_intervention']), code: z.string().nullable() }).nullable(),
  /** Read from the stored result of a legacy operation: the deployment stopped short, or a backup was not verified. */
  deployment_incomplete: z.boolean(),
  backup_unverified: z.boolean(),
  retry: z.strictObject({ allowed: z.boolean(), reason: z.enum(['shared_not_retryable', 'only_failed_read_operation']).nullable() }),
})
export type PlatformOperationDetail = z.infer<typeof platformOperationDetailSchema>
