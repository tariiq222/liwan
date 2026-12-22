import { z } from 'zod'
import { commercialModeSchema, hostingModelSchema } from '../../index.js'
import { platformInstantSchema, platformListSchema, platformPageInputSchema } from './common.js'
import { platformOperationSchema } from './operations.js'

export const platformWorkspaceListInputSchema = platformPageInputSchema.extend({ q: z.string().trim().min(1).max(100).optional(), mode: commercialModeSchema.optional() })
export type PlatformWorkspaceListInput = z.infer<typeof platformWorkspaceListInputSchema>

export const platformWorkspaceStateInputSchema = z.strictObject({})

export const platformWorkspaceStatusSchema = z.enum(['registered', 'provisioning', 'active', 'needs_intervention', 'deleting', 'deleted'])

/** A policy entry as the entitlement contract carries it: a dotted feature key and a flag, a limit or null. */
export const platformPolicyKeySchema = z.string().regex(/^(?:[a-z][a-z0-9_]*\.)+[a-z][a-z0-9_]*$/)
export const platformPolicyValueSchema = z.union([z.boolean(), z.int().nonnegative(), z.null()])
const platformPolicySchema = z.record(platformPolicyKeySchema, platformPolicyValueSchema)

/** A workspace by its technical facts. `customer_id` is the owning customer's id only, never the customer's name or contact. */
export const platformWorkspaceSchema = z.strictObject({
  id: z.uuid(), name: z.string(), commercial_mode: commercialModeSchema, hosting_model: hostingModelSchema, inventory_target: z.string().regex(/^[a-z][a-z0-9._-]{0,63}$/),
  catalog_version: z.string().nullable(), catalog_tier: z.string().nullable(), status: platformWorkspaceStatusSchema,
  desired_policy: platformPolicySchema.nullable(), observed_policy: platformPolicySchema.nullable(), policy_revision: z.int().nonnegative().nullable(),
  health_checked_at: platformInstantSchema.nullable(), operations_enabled: z.boolean(), created_at: platformInstantSchema, customer_id: z.uuid().nullable(),
})
export type PlatformWorkspace = z.infer<typeof platformWorkspaceSchema>

export const platformWorkspaceListSchema = platformListSchema(platformWorkspaceSchema)
export type PlatformWorkspaceList = z.infer<typeof platformWorkspaceListSchema>

export const PLATFORM_WORKSPACE_OPERATION_TYPES = ['tenant.create', 'tenant.inspect', 'health', 'backup', 'tenant.entitle'] as const
export const PLATFORM_WORKSPACE_RECENT_OPERATIONS = 5

/** Where a shared workspace's provisioning stands: stage, status and the error code, never the host or the first admin's login. */
export const platformProvisioningSchema = z.strictObject({ job_id: z.uuid().nullable(), status: z.string(), stage: z.string(), error_code: z.string().nullable() })

export const platformWorkspaceStateSchema = platformWorkspaceSchema.extend({
  available_operations: z.array(z.enum(PLATFORM_WORKSPACE_OPERATION_TYPES)),
  provisioning: platformProvisioningSchema.nullable(),
  recent_operations: z.array(platformOperationSchema).max(PLATFORM_WORKSPACE_RECENT_OPERATIONS),
})
export type PlatformWorkspaceState = z.infer<typeof platformWorkspaceStateSchema>
