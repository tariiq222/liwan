import type { Pool } from 'pg'
import { DERIVED_LIMIT_KEYS, isModuleFeature } from '@liwan/commercial-contracts/server'
import { PLATFORM_DELIVERY_REFUSALS, PLATFORM_SUBSCRIPTION_MAX_RELEASES, platformSubscriptionStateInputSchema, platformSubscriptionStateSchema, platformUsageMetricKeySchema } from '@liwan/commercial-contracts/platform/read'
import { loadMapping } from '../../billing-source/mapping.js'
import type { BillingSourceMapping } from '../../billing-source/mapping.js'
import { lastDeliveryError } from '../../billing-source/releases.js'
import { latestPublishedRelease } from '../../commercial/catalog-releases.js'
import { CommercialHttpError } from '../../commercial/lifecycle.js'
import type { PlatformRoute } from '../routes.js'
import { instantOf, instantOrNull, recordAnswer } from './common.js'
import { readSourcesFromEnv, type ReadSources } from './sources.js'
import { policyOf, WORKSPACE_FIELDS, WORKSPACE_FROM, workspaceItem, type WorkspaceRow } from './workspaces.js'

type SubscriptionRow = {
  subscription_id: string; revision: number; status: string; lines: { product_code: string; quantity: number }[] | null
  control_tenant_id: string | null; hold: string | null; held_since: Date | null
}
type StateRow = {
  source: string; status: string; suspension_reason: string | null
  release_id: string | null; applied_at: Date | null; features: Record<string, unknown> | null
}
/** One listed release, with the count and the first application over every release of the tenant. */
type ReleaseRow = { id: string; source: string; created_at: Date; applied_at: Date | null; total: number; first_applied_at: Date | null }

/** A tenant without a state row is billing's, as the database's release guard reads it. */
const DEFAULT_SOURCE = 'billing'

/**
 * The mapping file as it is on disk now, which may differ from the copy the worker loaded at its start. Null when it is unset or cannot
 * be read, so that a half-written file leaves the lines unnamed and never fails the read.
 */
function mappingOnDisk(path: string | undefined): BillingSourceMapping | null {
  if (!path) return null
  try {
    return loadMapping(path)
  } catch {
    console.error('[control-plane] billing source mapping unreadable; the platform read names no application')
    return null
  }
}

function productLines(mapping: BillingSourceMapping | null, lines: SubscriptionRow['lines']) {
  return (lines ?? []).map(({ product_code, quantity }) => {
    const product = mapping && Object.hasOwn(mapping.products, product_code) ? mapping.products[product_code]! : undefined
    return { product_code, quantity, kind: product?.kind ?? null, application: product && 'app' in product ? product.app : null }
  })
}

async function moduleCatalog(pool: Pool, applicationIds: ReadonlySet<string>) {
  const release = await latestPublishedRelease(pool)
  if (!release) return null
  return {
    catalog_release_id: release.id, catalog_version: release.version,
    applications: release.applications.filter(app => applicationIds.has(app.id)).map(app => ({
      id: app.id, name_ar: app.name_ar, name_en: app.name_en,
      modules: app.features.filter(isModuleFeature).map(feature => ({ key: feature.key, parent: feature.parent!, requires: feature.requires })),
      limits: app.features.filter(feature => feature.kind === 'limit' && !DERIVED_LIMIT_KEYS.has(feature.key)).map(feature => feature.key),
    })),
  }
}

/** Why the subscription is held. A failed delivery the workspace refused for a reason the team can settle says which one. */
async function holdOf(pool: Pool, row: SubscriptionRow) {
  if (!row.hold) return null
  const code = row.hold === 'delivery_failed' && row.control_tenant_id ? await lastDeliveryError(pool, row.control_tenant_id) : null
  return { reason: row.hold, refusal: PLATFORM_DELIVERY_REFUSALS.find(refusal => refusal === code) ?? null, held_since: instantOrNull(row.held_since) }
}

/** The latest fresh usage sample; an entry that is not a limit key with a number is left out. */
async function usageOf(pool: Pool, tenantId: string) {
  const row = (await pool.query<{ observed_at: Date; metrics: Record<string, unknown> }>(
    `SELECT observed_at,metrics FROM usage_snapshots WHERE tenant_id=$1 AND freshness='fresh' ORDER BY observed_at DESC,id DESC LIMIT 1`, [tenantId])).rows[0]
  if (!row) return null
  return { observed_at: instantOf(row.observed_at), metrics: Object.fromEntries(Object.entries(row.metrics).filter(([key, value]) => platformUsageMetricKeySchema.safeParse(key).success && typeof value === 'number' && value >= 0)) }
}

/** Everything that hangs on the bound workspace. */
async function deliveredOf(pool: Pool, tenantId: string) {
  const found: WorkspaceRow | undefined = (await pool.query(`SELECT ${WORKSPACE_FIELDS} FROM ${WORKSPACE_FROM} WHERE t.id=$1`, [tenantId])).rows[0]
  if (!found) throw new CommercialHttpError('not_found', 404)
  const host: string | null = (await pool.query('SELECT host FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenantId])).rows[0]?.host ?? null
  const state: StateRow | undefined = (await pool.query(`SELECT e.source,e.status,e.suspension_reason,r.id AS release_id,r.applied_at,r.entitlement->'features' AS features
    FROM entitlement_state e LEFT JOIN entitlement_releases r ON r.id=e.applied_release_id WHERE e.control_tenant_id=$1`, [tenantId])).rows[0]
  // The window aggregates are computed before the limit: they cover every release, listed or not.
  const releases: ReleaseRow[] = (await pool.query(`SELECT id,source,created_at,applied_at,count(*) OVER ()::int AS total,min(applied_at) OVER () AS first_applied_at
    FROM entitlement_releases WHERE control_tenant_id=$1 ORDER BY created_at DESC,id DESC LIMIT ${PLATFORM_SUBSCRIPTION_MAX_RELEASES}`, [tenantId])).rows
  return {
    source: state?.source ?? DEFAULT_SOURCE,
    workspace: { ...workspaceItem(found), host },
    entitlement: state ? { status: state.status, suspension_reason: state.suspension_reason } : null,
    applied: state?.release_id ? { release_id: state.release_id, applied_at: instantOrNull(state.applied_at), features: policyOf(state.features) ?? {} } : null,
    usage: await usageOf(pool, tenantId),
    releases: releases.map(release => ({ release_id: release.id, source: release.source, created_at: instantOf(release.created_at), applied_at: instantOrNull(release.applied_at) })),
    releases_total: releases[0]?.total ?? 0,
    first_applied_at: instantOrNull(releases[0]?.first_applied_at ?? null),
  }
}

const UNBOUND = { source: null, workspace: null, entitlement: null, applied: null, usage: null, releases: [], releases_total: 0, first_applied_at: null }

function subscriptionsState(sources: () => ReadSources): PlatformRoute<Record<string, never>> {
  return {
    name: 'subscriptions.state',
    method: 'POST',
    // The billing source's subscription id: a positive integer, short enough to stay exact as a number.
    pattern: /^\/v1\/platform\/subscriptions\/([1-9][0-9]{0,14})\/state$/,
    capability: 'workspaces.read',
    input: platformSubscriptionStateInputSchema,
    target: match => match[1]!,
    async handler({ pool, match }) {
      // Only the lines are taken from the snapshot: it also holds the customer's profile and the portal URL token.
      const row: SubscriptionRow | undefined = (await pool.query(`SELECT subscription_id::text,revision,status,snapshot->'lines' AS lines,control_tenant_id,hold,held_since
        FROM billing_source_subscriptions WHERE subscription_id=$1`, [match[1]!])).rows[0]
      if (!row) throw new CommercialHttpError('not_found', 404)
      const mapping = mappingOnDisk(sources().billingSourceMappingPath)
      const lines = productLines(mapping, row.lines)
      return recordAnswer(platformSubscriptionStateSchema, {
        subscription_id: Number(row.subscription_id), revision: row.revision, status: row.status,
        hold: await holdOf(pool, row),
        ...(row.control_tenant_id ? await deliveredOf(pool, row.control_tenant_id) : UNBOUND),
        mapping_available: mapping !== null,
        product_lines: lines,
        module_catalog: await moduleCatalog(pool, new Set(lines.flatMap(line => (line.application ? [line.application] : [])))),
      })
    },
  }
}

/** The route reads the operator mapping's path from `sources`, which tests replace; the mounted route reads the environment. */
export const createSubscriptionRoutes = (sources: () => ReadSources): readonly PlatformRoute[] => [subscriptionsState(sources)]

export const SUBSCRIPTION_ROUTES: readonly PlatformRoute[] = createSubscriptionRoutes(() => readSourcesFromEnv())
