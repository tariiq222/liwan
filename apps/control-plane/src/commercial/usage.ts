import type { Pool, PoolClient } from 'pg'
import { AI_ENTITLEMENT_KEYS, type UsageSnapshot, type UsageMetric } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { CommercialHttpError } from './http-error.js'

type Features = Record<string, boolean | number | null>
const BRANCH_LIMIT = 'branches.extra_limit'
const FRESH_MS = 15 * 60 * 1000
export const USAGE_MAX_AGE_MS = FRESH_MS
/** How long a tenant's older usage samples are kept. Every reader takes the latest sample only, and that one is never deleted. */
export const USAGE_SNAPSHOT_RETENTION_DAYS = 30
/** A warning ahead of time may rest on an older sample than a decision: one up to this old still tells where the customer stands. */
export const USAGE_PREVIEW_HOURS = 24

/** Gate booleans of a limit key come from the stored observation (Odoo's limit_gates), the same source as the
 * Odoo effect. An app is closed when it has gates and every one is false; an absent gate key is not false. */
function closed(gates: string[], features: Features): boolean {
  return gates.length > 0 && gates.every(gate => features[gate] === false)
}

export type Sample = { observed_at: Date; metrics: Record<string, number | null> | null; freshness: string; limit_gates: Record<string, string[]> | null }
type FitInput = { tenant_id: string | null; subscription_id: string; previous: Features; target: Features; now?: Date; branchArchiveIds?: string[]; ownedKeys?: readonly string[]; keepBranchLimit?: boolean }
/** Whether use fits a target: it does, it is above the first limit named, or the sample cannot tell for `key`. */
export type UsageFit = { fit: 'within' } | { fit: 'above'; key: string; used: number; agreed: number; observed_at: Date } | { fit: 'unknown'; key: string }

const latestSample = async (client: Pick<PoolClient, 'query'>, tenantId: string | null, lock = ''): Promise<Sample | undefined> => tenantId === null ? undefined
  : (await client.query(`SELECT observed_at,metrics,freshness,limit_gates FROM usage_snapshots WHERE tenant_id=$1 ORDER BY observed_at DESC,id DESC LIMIT 1 ${lock}`, [tenantId])).rows[0]

/** Both the issue of an agreement and the start of a scheduled one check against the applied entitlement. Same rule as Python's
 * check_downgrade: a numeric target limit is CHECKED when lowered (absent/null previous = unlimited) or when its
 * app reopens (closed before, open now); it is SKIPPED when its app is closed in the target.
 * A numeric key the previous entitlement has and the target dropped is lowered to zero, not skipped: deleting the
 * limit must not deliver past current use. `ownedKeys`, when given, limits the check to applications the
 * subscription owns, so a new closed key of an application it does not own is not a downgrade.
 * Metrics are keyed by limit key, in the limit's own unit (Odoo's _liwan_count_usage).
 * The branch limit is the exception, as in Python: it is ALWAYS checked against the active plus pending extra
 * branches (never skipped by gates, lowered or not) and needs no usage sample; only `keepBranchLimit` leaves an unchanged limit alone.
 * `usable` says whether the sample may be trusted for the purpose. */
async function usageFit(client: Pick<PoolClient, 'query'>, input: FitInput, sample: Sample | undefined, usable: boolean, extraBranches?: number): Promise<UsageFit> {
  const stored: Record<string, string[]> = sample?.limit_gates ?? {}
  const inScope = (key: string) => !input.ownedKeys || input.ownedKeys.includes(key)
  // A dropped numeric key is the same lowering as an explicit zero: the release no longer grants any of it.
  const targetOf = (key: string): Features[string] | undefined => key in input.target ? input.target[key]
    : typeof input.previous[key] === 'number' ? 0 : undefined
  const keys = [...new Set([...Object.keys(input.previous), ...Object.keys(input.target)])].sort()
  const lowering = keys.filter(key => {
    if (!inScope(key)) return false
    const next = targetOf(key)
    if (typeof next !== 'number' || key === BRANCH_LIMIT) return false
    const previous = input.previous[key]
    const lowered = previous === undefined || previous === null || (typeof previous === 'number' && next < previous)
    const gates = stored[key]
    // No stored gates: a reopen cannot be ruled out, so a key is checked when lowered or when any boolean flips to true.
    if (!Array.isArray(gates)) return lowered || Object.entries(input.target).some(([k, v]) => v === true && input.previous[k] !== true)
    if (closed(gates, input.target)) return false
    const reopened = closed(gates, input.previous) && gates.some(gate => input.target[gate] === true)
    return lowered || reopened
  })
  const branchLimit = inScope(BRANCH_LIMIT) ? targetOf(BRANCH_LIMIT) : undefined
  // `keepBranchLimit` is the tenant's own archive, add or restore under its places: the limit is not touched, so a tenant already over it (the places
  // are the limit it is delivered) can still archive down. Everyone else, sales included, is held to the live branches on every change.
  const previousBranchLimit = input.previous[BRANCH_LIMIT]
  const untouched = input.keepBranchLimit === true && typeof previousBranchLimit === 'number' && branchLimit === previousBranchLimit
  if (typeof branchLimit === 'number' && !untouched) {
    const count = extraBranches ?? (await client.query(`SELECT count(*)::int AS n FROM commercial_branches
      WHERE subscription_id=$1 AND kind='extra' AND state IN ('active','pending') AND NOT read_only AND NOT (id=ANY($2::uuid[]))`,
    [input.subscription_id, input.branchArchiveIds ?? []])).rows[0].n
    if (count > branchLimit) return { fit: 'above', key: BRANCH_LIMIT, used: count, agreed: branchLimit, observed_at: input.now ?? new Date() }
  }
  for (const key of lowering) {
    const used = sample?.metrics?.[key], agreed = targetOf(key) as number
    if (!sample || !usable || typeof used !== 'number' || !Number.isFinite(used) || used < 0 || !Array.isArray(stored[key])) return { fit: 'unknown', key }
    if (used > agreed) return { fit: 'above', key, used, agreed, observed_at: sample.observed_at }
  }
  return { fit: 'within' }
}

const ageOf = (sample: Sample, now: Date) => now.getTime() - new Date(sample.observed_at).getTime()

/** The gate before anything is sold or delivered: it holds the tenant and its sample, and only a fresh one counts. */
export async function assertDowngradeFitsUsage(client: Pick<PoolClient, 'query'>, input: FitInput) {
  if (input.tenant_id) await client.query('SELECT id FROM tenants WHERE id=$1 FOR SHARE', [input.tenant_id])
  const sample = await latestSample(client, input.tenant_id, 'FOR SHARE')
  const result = await usageFit(client, input, sample, sample?.freshness === 'fresh' && ageOf(sample, input.now ?? new Date()) <= FRESH_MS)
  if (result.fit === 'unknown') throw new CommercialHttpError('usage_unavailable', 409, result.key)
  if (result.fit === 'above') throw new CommercialHttpError('downgrade_below_usage', 422, result.key, { used: String(result.used) })
}

/** The latest sample of each of these tenants, in one read. A tenant with none is absent. */
export async function latestSamples(client: Pick<PoolClient, 'query'>, tenantIds: string[]): Promise<Map<string, Sample>> {
  const { rows } = await client.query(`SELECT DISTINCT ON (tenant_id) tenant_id,observed_at,metrics,freshness,limit_gates FROM usage_snapshots WHERE tenant_id=ANY($1::uuid[])
    ORDER BY tenant_id,observed_at DESC,id DESC`, [tenantIds])
  return new Map(rows.map(({ tenant_id, ...sample }) => [tenant_id, sample as Sample]))
}

/** The live extra branches of each of these subscriptions, in one read, as the rule counts them for a preview. A subscription with none is absent. */
export async function extraBranchCounts(client: Pick<PoolClient, 'query'>, subscriptionIds: string[]): Promise<Map<string, number>> {
  const { rows } = await client.query(`SELECT subscription_id,count(*)::int AS n FROM commercial_branches
    WHERE subscription_id=ANY($1::uuid[]) AND kind='extra' AND state IN ('active','pending') AND NOT read_only GROUP BY subscription_id`, [subscriptionIds])
  return new Map(rows.map(row => [row.subscription_id, row.n]))
}

/** What a preview of many subscriptions reads once for all of them: their latest samples and their extra branches. */
export type PreviewReads = { samples: ReadonlyMap<string, Sample>; branches: ReadonlyMap<string, number> }

/** The same rule asked ahead of time, for a warning only: it locks nothing and decides nothing. `reads`, when given, are what the tenants and subscriptions asked about already have read. */
export async function previewUsageFit(client: Pick<PoolClient, 'query'>, input: FitInput & { now: Date }, reads?: PreviewReads): Promise<UsageFit> {
  const sample = reads ? (input.tenant_id === null ? undefined : reads.samples.get(input.tenant_id)) : await latestSample(client, input.tenant_id)
  return usageFit(client, input, sample, !!sample && sample.freshness !== 'unavailable' && ageOf(sample, input.now) <= USAGE_PREVIEW_HOURS * 3_600_000, reads ? reads.branches.get(input.subscription_id) ?? 0 : undefined)
}

const UNITS: Record<string, UsageMetric['unit']> = {
  'users.limit': 'users', 'storage.limit_mb': 'mebibytes', [BRANCH_LIMIT]: 'extra_branches',
  users: 'users', projects: 'projects', attachment_bytes: 'attachment_bytes', extra_branches: 'extra_branches',
}
/** Pre-Phase-3 samples stored operational counters (bytes for storage). When a sample has no limit-keyed
 * metric, the limit key is shown against its legacy counter, with the limit converted to that counter's unit. */
const LEGACY_COUNTERS: Record<string, { key: string; unit: UsageMetric['unit']; scale: number }> = {
  'users.limit': { key: 'users', unit: 'users', scale: 1 },
  'projects.max_projects': { key: 'projects', unit: 'projects', scale: 1 },
  'storage.limit_mb': { key: 'attachment_bytes', unit: 'attachment_bytes', scale: 1024 * 1024 },
  [BRANCH_LIMIT]: { key: 'extra_branches', unit: 'extra_branches', scale: 1 },
}

export interface SnapshotRow { observed_at: Date, metrics: Record<string, number | null>, freshness: string }

/** The usage of one tenant against `limits`, from its latest stored snapshot (`undefined` when it has none). */
export function usageOf(row: SnapshotRow | undefined, limits: Record<string, number | null>, now: Date): Pick<UsageSnapshot, 'observed_at' | 'freshness' | 'metrics'> {
  const observed = row ? row.observed_at : null
  const stored: Record<string, number | null> = row?.metrics ?? {}
  const freshness = !row || row.freshness === 'unavailable' ? 'unavailable'
    : row.freshness === 'stale' || now.getTime() - observed!.getTime() > FRESH_MS ? 'stale' : 'fresh'
  const metrics: UsageMetric[] = Object.keys(limits).filter(key => !AI_ENTITLEMENT_KEYS.includes(key)).map(key => {
    const legacy = LEGACY_COUNTERS[key]
    const counter = !(key in stored) && legacy && legacy.key in stored ? legacy : { key, unit: UNITS[key] ?? 'count', scale: 1 }
    const v = freshness === 'unavailable' ? null : stored[counter.key]
    const used = typeof v === 'number' ? v : null
    const raw = limits[key]
    const limit = raw === null || raw === undefined ? null : raw * counter.scale
    return { key, used, limit, unit: counter.unit, reason: used === null ? 'not_collected' : null }
  })
  return { observed_at: observed ? observed.toISOString() : null, freshness, metrics }
}

export async function getUsage(pool: Pool, input: { tenant_id: string; limits: Record<string, number | null>; now?: Date }): Promise<UsageSnapshot> {
  const now = input.now ?? new Date()
  const r = await pool.query('SELECT observed_at, metrics, freshness FROM usage_snapshots WHERE tenant_id=$1 ORDER BY observed_at DESC, id DESC LIMIT 1', [input.tenant_id])
  return { tenant_id: input.tenant_id, ...usageOf(r.rows[0], input.limits, now) }
}

export async function recordUsage(pool: Pool, input: { tenant_id: string; observed_at: Date; metrics: Record<string, number | null>; limit_gates?: Record<string, string[]>; excess?: Record<string, number>; source: string }): Promise<void> {
  await transaction(pool, async client => {
    // Serializes ingestion with the transactional downgrade check, including the first sample.
    await client.query('SELECT id FROM tenants WHERE id=$1 FOR UPDATE', [input.tenant_id])
    await client.query(
      `INSERT INTO usage_snapshots(tenant_id, observed_at, freshness, metrics, limit_gates, source, excess) VALUES($1,$2,'fresh',$3::jsonb,$4::jsonb,$5,$6::jsonb)`,
      [input.tenant_id, input.observed_at, JSON.stringify(input.metrics), input.limit_gates ? JSON.stringify(input.limit_gates) : null, input.source, input.excess ? JSON.stringify(input.excess) : null])
    // The tenant row is locked, so this tenant's samples are pruned by one writer at a time.
    await client.query(`DELETE FROM usage_snapshots WHERE tenant_id=$1 AND observed_at < now() - make_interval(days => $2)
      AND id <> (SELECT id FROM usage_snapshots WHERE tenant_id=$1 ORDER BY observed_at DESC, id DESC LIMIT 1)`, [input.tenant_id, USAGE_SNAPSHOT_RETENTION_DAYS])
  })
}
