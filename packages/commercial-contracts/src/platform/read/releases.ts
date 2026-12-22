import { z } from 'zod'
import { platformInstantSchema, platformListSchema } from './common.js'

/** A technical id (a tier, a module, a catalog version part): lowercase letters, digits and `_ . -`. */
export const TECHNICAL_ID_PATTERN = /^[a-z0-9][a-z0-9_.-]{0,63}$/
const technicalId = z.string().regex(TECHNICAL_ID_PATTERN)

// --- the catalog versions the console shows -------------------------------------------------------------------------------

/** The longest catalog version the importer accepts (`^[a-zA-Z0-9._-]{1,100}$`). */
export const CATALOG_VERSION_MAX = 100
/** The bounds of the solution summary and of the names in it. */
export const CATALOG_MAX_BASE_MODULES = 200
export const CATALOG_MAX_TIERS = 50
export const CATALOG_NAME_MAX = 120

export const platformCatalogStatusSchema = z.enum(['draft', 'validated', 'published'])

/** The part of a tier the console lists; its description, features and limits stay in the catalog source. */
export const platformCatalogTierSchema = z.strictObject({ id: technicalId, name: z.string().max(CATALOG_NAME_MAX), sellable: z.boolean() })

/** A bounded summary of the solution document: the base modules and the tiers it defines. */
export const platformCatalogSolutionSchema = z.strictObject({
  base_modules: z.array(technicalId).max(CATALOG_MAX_BASE_MODULES),
  tiers: z.array(platformCatalogTierSchema).max(CATALOG_MAX_TIERS),
})

export const platformCatalogVersionSchema = z.strictObject({
  id: z.uuid(), version: z.string().max(CATALOG_VERSION_MAX), status: platformCatalogStatusSchema, solution: platformCatalogSolutionSchema,
  created_at: platformInstantSchema, published_at: platformInstantSchema.nullable(),
  /** The staff display name, or the actor as stored (the operator) when it is not a staff account; null when no event records it. */
  imported_by: z.string().max(CATALOG_NAME_MAX).nullable(), published_by: z.string().max(CATALOG_NAME_MAX).nullable(),
})
export type PlatformCatalogVersion = z.infer<typeof platformCatalogVersionSchema>
export const platformCatalogListSchema = platformListSchema(platformCatalogVersionSchema)
export type PlatformCatalogList = z.infer<typeof platformCatalogListSchema>

// --- the release state a host reports -------------------------------------------------------------------------------------

/** A report older than this is stale; the reporter's docs and tests use the same number. */
export const HOST_RELEASE_STALE_AFTER_SECONDS = 1800
/** A report dated further ahead than this is stale too: a host with a bad clock is never fresh. */
export const HOST_RELEASE_FUTURE_SKEW_SECONDS = 60
export const HOST_RELEASE_CONTRACT = 1
/** The most pools one host reports (a host serves one today). */
export const HOST_RELEASE_MAX_POOLS = 16

/**
 * The backup evidence files `<slug>.drill.json` and `<slug>.watch.json` share the report directory: a workspace slug `host-release` would
 * make `host-release.drill.json` look like a report of a host called `drill`. These two ids are never hosts.
 */
export const HOST_ID_RESERVED = ['drill', 'watch'] as const
export const HOST_ID_PATTERN = new RegExp(`^(?!(?:${HOST_ID_RESERVED.join('|')})$)[a-z0-9][a-z0-9-]{0,62}$`)
export const hostIdSchema = z.string().regex(HOST_ID_PATTERN)
const poolIdSchema = z.string().regex(/^[a-z][a-z0-9]{0,15}$/)
const commitSchema = z.string().regex(/^[0-9a-f]{40}$/)
const refSchema = z.string().regex(/^[A-Za-z0-9._/-]{1,200}$/)

/** Only commits, refs, phases, instants and codes: never a snapshot name, a path, a tenant or a message. */
export const platformPoolReleaseSchema = z.strictObject({
  served: z.strictObject({ commit: commitSchema, ref: refSchema, at: platformInstantSchema }).nullable(),
  run: z.strictObject({ commit: commitSchema, ref: refSchema, phase: z.string().regex(/^[a-z][a-z0-9_]{0,47}$/), updatedAt: platformInstantSchema }).nullable(),
  halted: z.strictObject({ code: z.string().regex(/^[a-z][a-z0-9_]{0,63}$/) }).nullable(),
  grace: z.strictObject({ commit: commitSchema, previous: commitSchema, committedAt: platformInstantSchema, expiresAt: platformInstantSchema }).nullable(),
})
export type PlatformPoolRelease = z.infer<typeof platformPoolReleaseSchema>

/** The file `deploy/release/host_report.py` writes as `host-release.<host-id>.json`. */
export const hostReleaseFileSchema = z.strictObject({
  contract: z.literal(HOST_RELEASE_CONTRACT),
  host_id: hostIdSchema,
  observed_at: platformInstantSchema,
  order: z.array(poolIdSchema).min(1).max(HOST_RELEASE_MAX_POOLS),
  pools: z.record(poolIdSchema, platformPoolReleaseSchema),
}).refine(file => {
  const reported = Object.keys(file.pools).sort()
  return new Set(file.order).size === file.order.length && reported.length === file.order.length && [...file.order].sort().every((id, index) => id === reported[index])
}, { message: 'order must list every reported pool once' })
export type HostReleaseFile = z.infer<typeof hostReleaseFileSchema>

export const platformHostPoolSchema = platformPoolReleaseSchema.extend({ pool_id: poolIdSchema })

export const platformHostReleaseSchema = z.strictObject({
  host_id: hostIdSchema,
  state: z.enum(['reported', 'unreadable']),
  /** Null for an unreadable report, which also lists no pool. */
  observed_at: platformInstantSchema.nullable(),
  age_seconds: z.int().nonnegative().nullable(),
  stale: z.boolean(),
  /** In the order the host upgrades them (the owner's pool first). */
  pools: z.array(platformHostPoolSchema).max(HOST_RELEASE_MAX_POOLS),
})
export type PlatformHostRelease = z.infer<typeof platformHostReleaseSchema>

export const HOST_REPORTS_NOT_CONFIGURED = 'host_reports_not_configured'
export const NO_HOST_REPORTS = 'no_host_reports'
export const platformHostReleaseListSchema = platformListSchema(platformHostReleaseSchema).extend({
  stale_after_seconds: z.literal(HOST_RELEASE_STALE_AFTER_SECONDS),
  /** True when the directory holds more reports than the reader's cap: the list shows the first ones by id and `total` counts only those. */
  truncated: z.boolean(),
  /** Present only when the list is empty, and says why. */
  note: z.enum([HOST_REPORTS_NOT_CONFIGURED, NO_HOST_REPORTS]).optional(),
})
export type PlatformHostReleaseList = z.infer<typeof platformHostReleaseListSchema>
