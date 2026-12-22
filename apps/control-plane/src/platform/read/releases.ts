import {
  CATALOG_MAX_BASE_MODULES, CATALOG_MAX_TIERS, CATALOG_NAME_MAX, TECHNICAL_ID_PATTERN, HOST_RELEASE_FUTURE_SKEW_SECONDS, HOST_RELEASE_STALE_AFTER_SECONDS, HOST_REPORTS_NOT_CONFIGURED, NO_HOST_REPORTS, PLATFORM_READ_PAGE_SIZE,
  platformCatalogListSchema, platformHostReleaseListSchema, platformPageInputSchema,
  type HostReleaseFile, type PlatformHostRelease, type PlatformPageInput,
} from '@liwan/commercial-contracts/platform/read'
import type { Pool } from 'pg'
import type { PlatformRoute } from '../routes.js'
import { instantOf, instantOrNull, listAnswer, pageOffset } from './common.js'
import { hostReportDirectory, listHostReportIds, readHostReport } from './report-file.js'
import { readSourcesFromEnv, type ReadSources } from './sources.js'

// --- releases.catalog -----------------------------------------------------------------------------------------------------

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value)
const technicalIds = (value: unknown): string[] => (Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string' && TECHNICAL_ID_PATTERN.test(id)) : [])

/** The bounded part of the stored solution document the console lists: the base modules and each tier's id, name and sellable flag. */
function solutionSummary(solution: unknown) {
  const document = isRecord(solution) ? solution : {}
  const tiers = Array.isArray(document.tiers) ? document.tiers : []
  return {
    base_modules: technicalIds(document.base_modules).slice(0, CATALOG_MAX_BASE_MODULES),
    tiers: tiers.flatMap(tier => (isRecord(tier) && typeof tier.id === 'string' && TECHNICAL_ID_PATTERN.test(tier.id)
      ? [{ id: tier.id, name: typeof tier.name === 'string' ? tier.name.slice(0, CATALOG_NAME_MAX) : tier.id, sellable: tier.sellable === true }]
      : [])).slice(0, CATALOG_MAX_TIERS),
  }
}

type CatalogRow = { id: string; version: string; status: string; solution: unknown; created_at: Date; published_at: Date | null }

/** Who imported and who published each entry: a staff account resolves to its display name, any other actor (the operator) stays as stored. */
async function catalogActors(pool: Pool, ids: string[]): Promise<Map<string, string>> {
  if (!ids.length) return new Map()
  const events = await pool.query<{ subject: string; action: string; actor: string }>(
    `SELECT DISTINCT ON (a.subject,a.action) a.subject,a.action,COALESCE(v.display_name,a.actor) AS actor
       FROM audit_events a LEFT JOIN vendor_accounts v ON a.actor='account:'||v.id
      WHERE a.subject=ANY($1::text[]) AND a.action IN ('catalog.imported','catalog.publish')
      ORDER BY a.subject,a.action,a.created_at DESC,a.id DESC`, [ids])
  return new Map(events.rows.map(row => [`${row.subject}:${row.action}`, row.actor.slice(0, CATALOG_NAME_MAX)]))
}

const releasesCatalog: PlatformRoute<PlatformPageInput> = {
  name: 'releases.catalog',
  method: 'POST',
  pattern: /^\/v1\/platform\/releases\/catalog$/,
  capability: 'releases.read',
  input: platformPageInputSchema,
  target: () => null,
  async handler({ pool, input }) {
    const [total, page] = await Promise.all([
      pool.query<{ total: number }>('SELECT count(*)::int AS total FROM catalog_entries'),
      pool.query<CatalogRow>('SELECT id,version,status,solution,created_at,published_at FROM catalog_entries ORDER BY created_at DESC,id LIMIT $1 OFFSET $2', [PLATFORM_READ_PAGE_SIZE, pageOffset(input.page)]),
    ])
    const actors = await catalogActors(pool, page.rows.map(row => row.id))
    return listAnswer(platformCatalogListSchema, input.page, page.rows.map(row => ({
      id: row.id, version: row.version, status: row.status, solution: solutionSummary(row.solution),
      created_at: instantOf(row.created_at), published_at: instantOrNull(row.published_at),
      imported_by: actors.get(`${row.id}:catalog.imported`) ?? null, published_by: actors.get(`${row.id}:catalog.publish`) ?? null,
    })), total.rows[0]!.total)
  },
}

// --- releases.hosts -------------------------------------------------------------------------------------------------------

type HostAnswer = { items: PlatformHostRelease[]; total: number; truncated: boolean; note?: typeof HOST_REPORTS_NOT_CONFIGURED | typeof NO_HOST_REPORTS }

const unreadableHost = (hostId: string): PlatformHostRelease => ({ host_id: hostId, state: 'unreadable', observed_at: null, age_seconds: null, stale: true, pools: [] })

/** A host is stale when its report is older than the threshold, or dated more than the skew ahead of now (a bad clock is never fresh). */
function reportedHost(file: HostReleaseFile, now: Date): PlatformHostRelease {
  const elapsedSeconds = (now.getTime() - Date.parse(file.observed_at)) / 1000
  return {
    host_id: file.host_id, state: 'reported', observed_at: file.observed_at, age_seconds: Math.max(0, Math.floor(elapsedSeconds)),
    stale: elapsedSeconds > HOST_RELEASE_STALE_AFTER_SECONDS || elapsedSeconds < -HOST_RELEASE_FUTURE_SKEW_SECONDS,
    pools: file.order.map(poolId => {
      const { served, run, halted, grace } = file.pools[poolId]!
      return {
        pool_id: poolId,
        served: served && { commit: served.commit, ref: served.ref, at: served.at },
        run: run && { commit: run.commit, ref: run.ref, phase: run.phase, updatedAt: run.updatedAt },
        halted: halted && { code: halted.code },
        grace: grace && { commit: grace.commit, previous: grace.previous, committedAt: grace.committedAt, expiresAt: grace.expiresAt },
      }
    }),
  }
}

async function hostReleases(sources: ReadSources, page: number, now: Date): Promise<HostAnswer> {
  const directory = await hostReportDirectory(sources.backupReportDir)
  if (!directory) return { items: [], total: 0, truncated: false, note: HOST_REPORTS_NOT_CONFIGURED }
  const { ids, truncated } = await listHostReportIds(directory)
  if (!ids.length) return { items: [], total: 0, truncated, note: NO_HOST_REPORTS }
  const pageIds = ids.slice(pageOffset(page), pageOffset(page) + PLATFORM_READ_PAGE_SIZE)
  const items = await Promise.all(pageIds.map(async id => {
    const file = await readHostReport(directory, id)
    return file ? reportedHost(file, now) : unreadableHost(id)
  }))
  return { items, total: ids.length, truncated }
}

function releasesHosts(sources: () => ReadSources, now: () => Date): PlatformRoute<PlatformPageInput> {
  return {
    name: 'releases.hosts',
    method: 'POST',
    pattern: /^\/v1\/platform\/releases\/hosts$/,
    capability: 'releases.read',
    input: platformPageInputSchema,
    target: () => null,
    async handler({ input }) {
      const { items, total, truncated, note } = await hostReleases(sources(), input.page, now())
      return {
        status: 200 as const,
        data: platformHostReleaseListSchema.parse({ items, total, page: input.page, page_size: PLATFORM_READ_PAGE_SIZE, stale_after_seconds: HOST_RELEASE_STALE_AFTER_SECONDS, truncated, ...(note ? { note } : {}) }),
      }
    },
  }
}

/** The host routes read the report directory from `sources` and the clock from `now`, which tests replace; the mounted routes read the environment and the real clock. */
export const createReleaseRoutes = (sources: () => ReadSources, now: () => Date = () => new Date()): readonly PlatformRoute[] => [releasesCatalog, releasesHosts(sources, now)]

export const RELEASE_ROUTES: readonly PlatformRoute[] = createReleaseRoutes(() => readSourcesFromEnv())
