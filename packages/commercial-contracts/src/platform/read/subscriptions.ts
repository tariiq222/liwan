import { z } from 'zod'
import { platformInstantSchema } from './common.js'
import { platformPolicyKeySchema, platformPolicyValueSchema, platformWorkspaceSchema } from './workspaces.js'

export const platformSubscriptionStateInputSchema = z.strictObject({})

/** The most releases listed; the newest come first. */
export const PLATFORM_SUBSCRIPTION_MAX_RELEASES = 25

export const platformEntitlementSourceSchema = z.enum(['billing', 'billing_source', 'manual'])

/** Why the control plane is not in step with the subscription. */
export const PLATFORM_SUBSCRIPTION_HOLDS = ['unbound', 'other_source', 'unmapped_code', 'compile_refused', 'awaiting_pull', 'awaiting_status_push',
  'delivery_in_flight', 'delivery_failed', 'tenant_unavailable', 'founding', 'founding_held', 'founding_failed'] as const

/** The refusals of a workspace that the team settles itself, each worded for it; any other failure of a delivery is the technical team's. */
export const PLATFORM_DELIVERY_REFUSALS = ['downgrade_below_usage'] as const

export const platformUsageMetricKeySchema = z.string().regex(/^[a-z][a-z0-9_.]*$/)

/** One line of the stored snapshot with what the operator mapping makes of its code; `kind` is null for a code the mapping does not name. */
export const platformSubscriptionLineSchema = z.strictObject({
  product_code: z.string(), quantity: z.int().min(1), kind: z.string().nullable(), application: z.string().nullable(),
})

/** The modules of one application (the boolean features of the catalog release that name a parent, as the compiler reads them) and the keys of its limits. */
export const platformSubscriptionApplicationSchema = z.strictObject({
  id: z.string(), name_ar: z.string(), name_en: z.string(),
  modules: z.array(z.strictObject({ key: platformPolicyKeySchema, parent: platformPolicyKeySchema, requires: z.array(z.string()) })),
  limits: z.array(platformPolicyKeySchema),
})

/**
 * One subscription of the billing source and what was delivered for it. `workspace`, `source`, `entitlement`, `applied` and `usage`
 * are null and `releases` is empty while no workspace is bound.
 */
export const platformSubscriptionStateSchema = z.strictObject({
  subscription_id: z.int().positive(), revision: z.int().min(1), status: z.enum(['founding', 'active', 'suspended', 'ended']),
  /** `refusal`: why the workspace refused the last delivery, while the reason is `delivery_failed` and the team can settle it. */
  hold: z.strictObject({ reason: z.enum(PLATFORM_SUBSCRIPTION_HOLDS), refusal: z.enum(PLATFORM_DELIVERY_REFUSALS).nullable(), held_since: platformInstantSchema }).nullable(),
  source: platformEntitlementSourceSchema.nullable(),
  workspace: platformWorkspaceSchema.extend({ host: z.string().nullable() }).nullable(),
  entitlement: z.strictObject({ status: z.enum(['active', 'suspended', 'ended']), suspension_reason: z.enum(['non_payment', 'vendor']).nullable() }).nullable(),
  applied: z.strictObject({ release_id: z.uuid(), applied_at: platformInstantSchema.nullable(), features: z.record(platformPolicyKeySchema, platformPolicyValueSchema) }).nullable(),
  usage: z.strictObject({ observed_at: platformInstantSchema, metrics: z.record(platformUsageMetricKeySchema, z.number().nonnegative()) }).nullable(),
  /**
   * The lines are named by the operator mapping file as it is on disk when the answer is made, which the delivery worker reads only when
   * it starts. False when the file is not configured or cannot be read: every line then has a null `kind` and `application`.
   */
  mapping_available: z.boolean(),
  product_lines: z.array(platformSubscriptionLineSchema),
  /** From the latest published catalog release, for the applications the lines map to; null when none is published. */
  module_catalog: z.strictObject({ catalog_release_id: z.uuid(), catalog_version: z.string(), applications: z.array(platformSubscriptionApplicationSchema) }).nullable(),
  /** The newest releases of the workspace, newest first; `releases_total` counts them all, so a larger number says the list is cut. */
  releases: z.array(z.strictObject({ release_id: z.uuid(), source: platformEntitlementSourceSchema, created_at: platformInstantSchema, applied_at: platformInstantSchema.nullable() }))
    .max(PLATFORM_SUBSCRIPTION_MAX_RELEASES),
  releases_total: z.int().nonnegative(),
  /** The earliest application over every release of the workspace, listed or not. */
  first_applied_at: platformInstantSchema.nullable(),
})
export type PlatformSubscriptionState = z.infer<typeof platformSubscriptionStateSchema>
