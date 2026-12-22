import { z } from 'zod'
import { AUDIT_OPERATION_STATUSES, AUDIT_OPERATION_TYPES, auditEventSchema, auditListQuerySchema, auditSubjectKindSchema } from '../../audit.js'
import { platformAuditEventSchema, platformAuditResultSchema, platformCapabilitySchema, platformActorIdSchema } from '../index.js'
import { platformListSchema, platformPageInputSchema } from './common.js'

// The filter fields are the console's own (`GET /v1/audit`); only `page` differs, a number here. The console's free-text `q` is left out:
// it matches customer names and invoice numbers, so on this API it would answer whether a customer exists.
const { action, actor, customer_id, from, to } = auditListQuerySchema.shape

export const platformAuditListInputSchema = platformPageInputSchema.extend({ action, actor, customer_id, from, to })
  .refine(input => !input.from || !input.to || input.from <= input.to, { path: ['to'], message: 'The end day precedes the start day' })
export type PlatformAuditListInput = z.infer<typeof platformAuditListInputSchema>

/**
 * The kinds whose record name stays in `subject_ref`: names of the platform's own records (workspaces, jobs, catalog, plans, bundles, staff accounts).
 * For every other kind the name is a customer's name or an invoice number, which is customer business data: it is null and the ids stay.
 */
export const PLATFORM_AUDIT_NAMED_SUBJECT_KINDS = ['tenant', 'shared_job', 'catalog', 'plan', 'bundle', 'account'] as const satisfies readonly z.infer<typeof auditSubjectKindSchema>[]

/**
 * The actions whose reason is text a staff member typed about a platform record (a catalog, a workspace, an operation, a plan, a bundle, a
 * staff account or a platform actor), the same operational reason the console shows. Every other action returns `reason: null`:
 * a reason can carry an exception message or a path (`shared_job.*`, `catalog.sync_failed`), the typed login of a failed sign-in
 * (`auth.*`), or a staff note about a customer, an invoice or a payment. A new action is hidden until it is listed here.
 */
export const PLATFORM_AUDIT_REASON_ACTIONS: readonly string[] = [
  'account.disabled', 'account.enabled', 'account.invited', 'account.reset_issued', 'account.roles_set',
  'bundle.created', 'bundle.deleted', 'bundle.edit', 'bundle.publish', 'bundle.restore', 'bundle.revision_created', 'bundle.validate', 'bundle.withdraw',
  'catalog.imported', 'catalog.publish', 'catalog.validate',
  'plan.created', 'plan.deleted', 'plan.edit', 'plan.publish', 'plan.restore', 'plan.revision_created', 'plan.validate', 'plan.withdraw', 'plan.withdrawn_by_publish',
  'platform_actor.granted', 'platform_actor.revoked',
  'restore.approved',
  'tenant.operations.disabled', 'tenant.operations.enabled', 'tenant.registered',
  ...AUDIT_OPERATION_TYPES.flatMap(type => AUDIT_OPERATION_STATUSES.map(status => `operation.${type}.${status}`)),
]

/** The console's event, except that the subject is a record id or an account only and the reason can be withheld (see `PLATFORM_AUDIT_REASON_ACTIONS`). */
export const platformAuditItemSchema = auditEventSchema.extend({ subject: z.string().nullable(), reason: z.string().nullable() })
export type PlatformAuditItem = z.infer<typeof platformAuditItemSchema>
export const platformAuditListSchema = platformListSchema(platformAuditItemSchema)
export type PlatformAuditList = z.infer<typeof platformAuditListSchema>

export const platformCallListInputSchema = platformPageInputSchema.extend({
  actor_user_id: platformActorIdSchema.optional(), capability: platformCapabilitySchema.optional(), result: platformAuditResultSchema.optional(), route: z.string().trim().min(1).max(100).optional(),
})
export type PlatformCallListInput = z.infer<typeof platformCallListInputSchema>

export const platformCallListSchema = platformListSchema(platformAuditEventSchema)
export type PlatformCallList = z.infer<typeof platformCallListSchema>
