import { z } from 'zod'

/** The business time zone: periods, renewals, audit days and every time the vendor console shows are cut on this clock (UTC+3 all year, no DST). */
export const BUSINESS_TIME_ZONE = 'Asia/Riyadh'

const MAX = Number.MAX_SAFE_INTEGER
/** The largest value of a PostgreSQL `integer` column; a bigger one is a 500 (22003), so it is refused where it is parsed. */
export const INT4_MAX = 2_147_483_647
/** The largest capacity a workspace accepts for a limit: `validate_features` in tools/shared_saas_lifecycle/subscription_effect.py
 * refuses a feature value above it, so a limit above it could be agreed and then never applied. */
export const MAX_ENTITLEMENT_LIMIT = 1_000_000_000
const dotted = /^(?:[a-z][a-z0-9_]*\.)+[a-z][a-z0-9_]*$/
const sha = z.string().regex(/^[a-f0-9]{64}$/)

export const revisionIdSchema = z.uuid()
export const moneySchema = z.strictObject({
  currency: z.string().regex(/^[A-Z]{3}$/), exponent: z.number().int().min(0).max(4),
  minor: z.number().int().min(0).max(MAX),
})
export const cadenceSchema = z.strictObject({ unit: z.enum(['month', 'year']), count: z.number().int().min(1).max(12) })
export const capacityMapSchema = z.record(z.string().regex(dotted), z.number().int().min(0).max(MAX_ENTITLEMENT_LIMIT).nullable())
/** The first customer administrator always counts against users.limit, so a limit must admit
 * them: a positive integer, or null for unlimited. */
export const USERS_LIMIT_KEY = 'users.limit'
export const admitsRequiredAdmin = (value: unknown) => value === null || (Number.isInteger(value) && (value as number) >= 1)
export const catalogFeatureSchema = z.strictObject({
  key: z.string().regex(dotted), kind: z.enum(['boolean', 'limit']), selectable: z.boolean(),
  requires: z.array(z.string().regex(dotted)), enforcement_refs: z.array(z.string().min(1)),
  ceiling: z.number().int().min(0).max(1_000_000_000).optional(),
}).refine((feature) => feature.kind === 'limit' || feature.ceiling === undefined, {
  message: 'Only limit features may declare a ceiling', path: ['ceiling'],
})
export const catalogApplicationSchema = z.strictObject({
  id: z.string().regex(/^[a-z][a-z0-9_]*$/), name_ar: z.string().min(1), name_en: z.string().min(1),
  modules: z.array(z.string()), requires_apps: z.array(z.string()), conflicts_with_apps: z.array(z.string()),
  /** An agreement may grant this application: the core tier is always included, every other tier may be selected. */
  selectable: z.boolean(),
  /** A customer may buy this application. Omitted means it is not for sale: a catalog that predates the flag, or a
   * tier the release installs without selling. The current release states it on every non-core tier. */
  sellable: z.boolean().optional(), features: z.array(catalogFeatureSchema),
})
export const catalogReleaseSchema = z.strictObject({
  id: revisionIdSchema, version: z.string().min(1).max(100), source_digest: sha, artifact_digest: sha,
  base_modules: z.array(z.string()).optional(), applications: z.array(catalogApplicationSchema),
})
export const entitlementSnapshotSchema = z.strictObject({
  catalog_release_id: revisionIdSchema, modules: z.array(z.string()),
  features: z.record(z.string(), z.union([z.boolean(), z.number().int(), z.null()])),
  compiler_version: z.string(), digest: sha,
})
/** What a charge or invoice line is for. An agreement writes `base`, `onboarding` and `ai_topup`; the others are on invoices issued before agreements, which stay as they were. */
export const chargeLineKindSchema = z.enum(['base', 'bundle', 'branch', 'users', 'storage', 'onboarding', 'ai_topup', 'discount', 'tax', 'adjustment'])
export const listEnvelopeSchema = <T extends z.ZodType>(item: T) =>
  z.strictObject({ items: z.array(item), total: z.number().int().min(0) })

export type Money = z.infer<typeof moneySchema>
export type Cadence = z.infer<typeof cadenceSchema>
export type CapacityMap = z.infer<typeof capacityMapSchema>
export type CatalogFeature = z.infer<typeof catalogFeatureSchema>
export type CatalogApplication = z.infer<typeof catalogApplicationSchema>
export type CatalogRelease = z.infer<typeof catalogReleaseSchema>
export type EntitlementSnapshot = z.infer<typeof entitlementSnapshotSchema>
