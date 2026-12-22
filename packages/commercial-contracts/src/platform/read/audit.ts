import { z } from 'zod'
import { auditEventSchema, auditListQuerySchema, auditSubjectKindSchema } from '../../audit.js'
import { platformAuditEventSchema, platformAuditResultSchema, platformCapabilitySchema, platformActorIdSchema } from '../index.js'
import { platformListSchema, platformPageInputSchema } from './common.js'

// The filter fields are the console's own (`GET /v1/audit`); only `page` differs, a number here.
const { q, action, actor, customer_id, from, to } = auditListQuerySchema.shape

export const platformAuditListInputSchema = platformPageInputSchema.extend({ q, action, actor, customer_id, from, to })
  .refine(input => !input.from || !input.to || input.from <= input.to, { path: ['to'], message: 'The end day precedes the start day' })
export type PlatformAuditListInput = z.infer<typeof platformAuditListInputSchema>

/**
 * The kinds whose record name stays in `subject_ref`: names of the platform's own records (workspaces, jobs, catalog, plans, bundles, staff accounts).
 * For every other kind the name is a customer's name or an invoice number, which is customer business data: it is null and the ids stay.
 */
export const PLATFORM_AUDIT_NAMED_SUBJECT_KINDS = ['tenant', 'shared_job', 'catalog', 'plan', 'bundle', 'account'] as const satisfies readonly z.infer<typeof auditSubjectKindSchema>[]

export const platformAuditItemSchema = auditEventSchema
export type PlatformAuditItem = z.infer<typeof platformAuditItemSchema>
export const platformAuditListSchema = platformListSchema(platformAuditItemSchema)
export type PlatformAuditList = z.infer<typeof platformAuditListSchema>

export const platformCallListInputSchema = platformPageInputSchema.extend({
  actor_user_id: platformActorIdSchema.optional(), capability: platformCapabilitySchema.optional(), result: platformAuditResultSchema.optional(), route: z.string().trim().min(1).max(100).optional(),
})
export type PlatformCallListInput = z.infer<typeof platformCallListInputSchema>

export const platformCallListSchema = platformListSchema(platformAuditEventSchema)
export type PlatformCallList = z.infer<typeof platformCallListSchema>
