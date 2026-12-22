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
 * The kinds whose record name stays in `subject_ref`: names of the platform's own records (workspaces, jobs, catalog, staff accounts).
 * For every other kind the name is a customer's name or an invoice number, which is customer business data: it is null and the ids stay.
 * Plans and bundles are not named: a revision can be offered to one customer (`audience_customer_id`), so its name can carry a private offer.
 */
export const PLATFORM_AUDIT_NAMED_SUBJECT_KINDS = ['tenant', 'shared_job', 'catalog', 'account'] as const satisfies readonly z.infer<typeof auditSubjectKindSchema>[]

/**
 * The actions whose reason is text a staff member typed about a platform record (a catalog, a workspace, an operation, a
 * staff account or a platform actor), the same operational reason the console shows. Every other action returns `reason: null`:
 * a reason can carry an exception message or a path (`shared_job.*`, `catalog.sync_failed`), the typed login of a failed sign-in
 * (`auth.*`), a staff note about a customer, an invoice or a payment, or a private offer (`plan.*`, `bundle.*`: a revision can be
 * targeted at one customer). A new action is hidden until it is listed here.
 */
export const PLATFORM_AUDIT_REASON_ACTIONS: readonly string[] = [
  'account.disabled', 'account.enabled', 'account.invited', 'account.reset_issued', 'account.roles_set',
  'catalog.imported', 'catalog.publish', 'catalog.validate',
  'platform_actor.granted', 'platform_actor.revoked',
  'restore.approved',
  'tenant.operations.disabled', 'tenant.operations.enabled', 'tenant.registered',
  ...AUDIT_OPERATION_TYPES.flatMap(type => AUDIT_OPERATION_STATUSES.map(status => `operation.${type}.${status}`)),
]

/**
 * An actor is shown only as a label: a system name, `account:<id>`, `platform:<id>` or a staff number. The column can also hold typed text
 * (an e-mail on a granted-by line), and anything with an `@` or a space is not a label; the staff display name is `actor_name`.
 */
export const PLATFORM_AUDIT_ACTOR_LABEL = /^[a-z][a-z0-9_.:-]{0,63}$|^\d{1,18}$/

/**
 * The console's event, except that the actor is a label only, the subject is a record id or an account only and the reason can be withheld
 * (see `PLATFORM_AUDIT_REASON_ACTIONS`).
 */
export const platformAuditItemSchema = auditEventSchema.extend({ actor: z.string().regex(PLATFORM_AUDIT_ACTOR_LABEL).nullable(), subject: z.string().nullable(), reason: z.string().nullable() })
export type PlatformAuditItem = z.infer<typeof platformAuditItemSchema>
export const platformAuditListSchema = platformListSchema(platformAuditItemSchema)
export type PlatformAuditList = z.infer<typeof platformAuditListSchema>

export const platformCallListInputSchema = platformPageInputSchema.extend({
  actor_user_id: platformActorIdSchema.optional(), capability: platformCapabilitySchema.optional(), result: platformAuditResultSchema.optional(), route: z.string().trim().min(1).max(100).optional(),
})
export type PlatformCallListInput = z.infer<typeof platformCallListInputSchema>

export const platformCallListSchema = platformListSchema(platformAuditEventSchema)
export type PlatformCallList = z.infer<typeof platformCallListSchema>
