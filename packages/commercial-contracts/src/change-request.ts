import { z } from 'zod'

// Wire shapes of the tenant's request to change its subscription (POST /v1/customer/change-request). The tenant never changes or prices
// its own subscription: it asks, and the request lands in the vendor leads inbox under its customer. The server (control plane) and
// the tenant app's relay parse with these same schemas.

export const CHANGE_REQUEST_TOPICS = ['apps', 'users', 'storage', 'branches', 'other'] as const
export const changeRequestTopicSchema = z.enum(CHANGE_REQUEST_TOPICS)
export type ChangeRequestTopic = z.infer<typeof changeRequestTopicSchema>

/** A customer may hold this many unanswered requests (new, contacted, qualified) and send this many in 24 hours. */
export const CHANGE_REQUEST_OPEN_LIMIT = 3
export const CHANGE_REQUEST_DAY_LIMIT = 3
export const CHANGE_REQUEST_MESSAGE_MAX = 1000

/** The numbers a tenant may name; every one is optional and none is a price or a commitment. */
export const changeRequestedSchema = z.strictObject({
  app_ids: z.array(z.string().regex(/^[a-z][a-z0-9_]*$/)).max(64).refine(ids => new Set(ids).size === ids.length, 'Duplicate application').optional(),
  users: z.number().int().min(1).max(100000).optional(),
  storage_gb: z.number().int().min(1).max(100000).optional(),
  extra_branches: z.number().int().min(0).max(1000).optional(),
})
export type ChangeRequested = z.infer<typeof changeRequestedSchema>

export const changeRequestBodySchema = z.strictObject({
  idempotency_key: z.uuid(),
  topics: z.array(changeRequestTopicSchema).min(1).max(5).refine(topics => new Set(topics).size === topics.length, 'Duplicate topic'),
  message: z.string().trim().min(1).max(CHANGE_REQUEST_MESSAGE_MAX),
  lang: z.enum(['ar', 'en']),
  requested: changeRequestedSchema.optional(),
})
export type ChangeRequestBody = z.infer<typeof changeRequestBodySchema>
