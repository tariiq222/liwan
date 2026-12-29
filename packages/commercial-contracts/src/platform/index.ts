import { z } from 'zod'

export * from './actions.js'
export * from './admin-contact.js'
export * from './workspace-backup.js'

/** What a Liwan user may be granted on the platform API. The control plane stores the grants; the Liwan instance only names the acting user. */
export const PLATFORM_CAPABILITIES = [
  'workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage', 'workspaces.support.enter', 'operations.manage', 'releases.read', 'backups.read', 'backups.start', 'health.read', 'ai_provider.manage', 'audit.read',
] as const
export const platformCapabilitySchema = z.enum(PLATFORM_CAPABILITIES)
export type PlatformCapability = z.infer<typeof platformCapabilitySchema>

/** The Odoo account number carried as signed display metadata; it never selects platform authority. */
export const platformActorIdSchema = z.int().positive()
/** Permanent per-account UUID; a database row number is display metadata only. */
export const platformActorSubjectSchema = z.uuidv4().regex(/^[0-9a-f-]{36}$/)
export const platformIssuerSchema = z.string().regex(/^[a-zA-Z0-9._-]{1,128}$/)

const instant = z.iso.datetime()

/** The signed body of every platform call: who acts, and the route's own input, which the route's schema parses after the signature is checked. */
export const platformRequestEnvelopeSchema = z.strictObject({
  actor_user_id: platformActorIdSchema,
  actor_subject: platformActorSubjectSchema,
  input: z.record(z.string(), z.unknown()),
})
export type PlatformRequestEnvelope = z.infer<typeof platformRequestEnvelopeSchema>

/** One immutable grant. Null issuer/subject identifies unresolved, revoked pre-subject history only. */
export const platformActorGrantSchema = z.strictObject({
  grant_id: z.uuid(), issuer: platformIssuerSchema.nullable(), subject: platformActorSubjectSchema.nullable(),
  user_id: platformActorIdSchema, capability: platformCapabilitySchema,
  granted_at: instant, granted_by: z.string(), grant_reason: z.string(),
  revoked_at: instant.nullable(), revoked_by: z.string().nullable(), revoke_reason: z.string().nullable(),
})
export type PlatformActorGrant = z.infer<typeof platformActorGrantSchema>

/** `authorized` is written before an action runs and has no status yet; the outcome row (`succeeded`, `refused` or `failed`) follows it. */
export const platformAuditResultSchema = z.enum(['authorized', 'succeeded', 'refused', 'failed'])
export type PlatformAuditResult = z.infer<typeof platformAuditResultSchema>

/** One authenticated platform call. `route` is the route's name, never the URL; `target` is the record it acted on. */
export const platformAuditEventSchema = z.strictObject({
  issuer: platformIssuerSchema.nullable(), actor_subject: platformActorSubjectSchema.nullable(), grant_id: z.uuid().nullable(),
  id: z.uuid(), actor_user_id: platformActorIdSchema, capability: platformCapabilitySchema, method: z.string(), route: z.string(),
  target: z.string().nullable(), result: platformAuditResultSchema, status: z.int().nullable(), code: z.string().nullable(), created_at: instant,
})
export type PlatformAuditEvent = z.infer<typeof platformAuditEventSchema>

/** Withdraw a customer's deletion request on the customer's behalf; the reason bounds are the vendor route's. */
export const platformDeletionWithdrawInputSchema = z.strictObject({ reason: z.string().trim().min(3).max(1000) })
export type PlatformDeletionWithdrawInput = z.infer<typeof platformDeletionWithdrawInputSchema>
