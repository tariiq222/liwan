import { z } from 'zod'
import { platformInstantSchema } from './common.js'
import { platformPolicyKeySchema, platformPolicyValueSchema, platformWorkspaceSchema } from './workspaces.js'

export const platformSubscriptionStateInputSchema = z.strictObject({})

export const platformEntitlementSourceSchema = z.enum(['billing', 'billing_source', 'manual'])

/** Why the control plane is not in step with the subscription. */
export const PLATFORM_SUBSCRIPTION_HOLDS = ['unbound', 'other_source', 'unmapped_code', 'compile_refused', 'awaiting_pull', 'awaiting_status_push',
  'delivery_in_flight', 'delivery_failed', 'tenant_unavailable'] as const

export const platformUsageMetricKeySchema = z.string().regex(/^[a-z][a-z0-9_.]*$/)

/** One line of the stored snapshot with what the operator mapping makes of its code; `kind` is null for a code the mapping does not name. */
export const platformSubscriptionLineSchema = z.strictObject({
  product_code: z.string(), quantity: z.int().min(1), kind: z.string().nullable(), application: z.string().nullable(),
})

/** The modules of one application: the features of the catalog release that name a parent. */
export const platformSubscriptionApplicationSchema = z.strictObject({
  id: z.string(), name_ar: z.string(), name_en: z.string(),
  modules: z.array(z.strictObject({ key: platformPolicyKeySchema, parent: platformPolicyKeySchema, requires: z.array(z.string()) })),
})

/**
 * One subscription of the billing source and what was delivered for it. `workspace`, `source`, `entitlement`, `applied` and `usage`
 * are null and `releases` is empty while no workspace is bound.
 */
export const platformSubscriptionStateSchema = z.strictObject({
  subscription_id: z.int().positive(), revision: z.int().min(1), status: z.enum(['founding', 'active', 'suspended', 'ended']),
  hold: z.strictObject({ reason: z.enum(PLATFORM_SUBSCRIPTION_HOLDS), held_since: platformInstantSchema }).nullable(),
  source: platformEntitlementSourceSchema.nullable(),
  workspace: platformWorkspaceSchema.extend({ host: z.string().nullable() }).nullable(),
  entitlement: z.strictObject({ status: z.enum(['active', 'suspended', 'ended']), suspension_reason: z.enum(['non_payment', 'vendor']).nullable() }).nullable(),
  applied: z.strictObject({ release_id: z.uuid(), applied_at: platformInstantSchema.nullable(), features: z.record(platformPolicyKeySchema, platformPolicyValueSchema) }).nullable(),
  usage: z.strictObject({ observed_at: platformInstantSchema, metrics: z.record(platformUsageMetricKeySchema, z.number().nonnegative()) }).nullable(),
  /** False when the control plane has no operator mapping: every line then has a null `kind` and `application`. */
  mapping_available: z.boolean(),
  product_lines: z.array(platformSubscriptionLineSchema),
  /** From the latest published catalog release, for the applications the lines map to; null when none is published. */
  module_catalog: z.strictObject({ catalog_release_id: z.uuid(), catalog_version: z.string(), applications: z.array(platformSubscriptionApplicationSchema) }).nullable(),
  /** Every release of the workspace, oldest first. */
  releases: z.array(z.strictObject({ release_id: z.uuid(), source: platformEntitlementSourceSchema, created_at: platformInstantSchema, applied_at: platformInstantSchema.nullable() })),
  first_applied_at: platformInstantSchema.nullable(),
})
export type PlatformSubscriptionState = z.infer<typeof platformSubscriptionStateSchema>
