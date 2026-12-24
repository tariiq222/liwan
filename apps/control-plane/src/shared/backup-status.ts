import { createHash } from 'node:crypto'
import { constants } from 'node:fs'
import { lstat, open } from 'node:fs/promises'
import { isAbsolute, join } from 'node:path'
import type { Pool } from 'pg'
import { z } from 'zod'
import {
  BACKUP_STATUS_PAGE_SIZE, backupDailySchema, backupOutcomeSchema, backupPruneSchema,
  backupStatusSchema, backupStorageSchema, backupWatchSchema, type BackupStatus,
} from '@liwan/commercial-contracts'
import { readCompletedRegistry, registryTenantIdSchema } from './registry-store.js'

const CONTROL_SOURCE = 'control-plane'
const MAX_REPORT_BYTES = 8192
const REPORT_MAX_AGE_MS = 90 * 60_000
const WATCH_MAX_AGE_MS = 15 * 60_000
const MAX_RPO_MS = 60 * 60_000
const timestamp = z.iso.datetime()
const identity = {
  version: z.literal(1),
  source: registryTenantIdSchema,
  binding_sha256: z.string().regex(/^[0-9a-f]{64}$/).nullable(),
}
const summarySchema = z.strictObject({
  ...identity,
  reported_at: timestamp,
  captured_at: timestamp.nullable(),
  outcome: backupOutcomeSchema,
  daily: backupDailySchema,
  prune: backupPruneSchema,
  storage: backupStorageSchema,
  rpo_breached: z.boolean().nullable(),
})
const drillReportSchema = z.strictObject({
  ...identity,
  finished_at: timestamp,
  captured_at: timestamp.nullable(),
  verified: z.boolean(),
  elapsed_seconds: z.number().nonnegative().nullable(),
})

const watchReportSchema = backupWatchSchema.extend(identity)

type Evidence = NonNullable<BackupStatus['control']>
type Scheduled = Evidence['scheduled']
type ReportRead = { state: 'read'; value: unknown } | { state: 'unknown' | 'uncovered' }

function unknownEvidence(state: 'unknown' | 'uncovered', reportedAt: string | null = null): Scheduled {
  return {
    state, reported_at: reportedAt, captured_at: null, outcome: 'unknown',
    daily: 'unknown', prune: 'unknown', storage: null, rpo_breached: null,
  }
}

async function readableReportDir(path: string | undefined) {
  if (!path || !isAbsolute(path)) return undefined
  try {
    const stat = await lstat(path)
    return stat.isDirectory() && !(stat.mode & 0o022) ? path : undefined
  } catch {
    return undefined
  }
}

/** Limit reads even if a file changes after stat. O_NOFOLLOW rejects links and
 * O_NONBLOCK prevents a FIFO from keeping a vendor request open. */
async function readReport(directory: string, filename: string): Promise<ReportRead> {
  try {
    const file = await open(join(directory, filename), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
    try {
      const stat = await file.stat()
      if (!stat.isFile() || stat.nlink !== 1 || (stat.mode & 0o022) !== 0 || stat.size > MAX_REPORT_BYTES) return { state: 'unknown' }
      const buffer = Buffer.alloc(MAX_REPORT_BYTES + 1)
      const { bytesRead } = await file.read(buffer)
      if (bytesRead !== stat.size) return { state: 'unknown' }
      const json = new TextDecoder('utf-8', { fatal: true }).decode(buffer.subarray(0, bytesRead))
      return { state: 'read', value: JSON.parse(json) as unknown }
    } finally {
      await file.close()
    }
  } catch (error) {
    return { state: (error as NodeJS.ErrnoException).code === 'ENOENT' ? 'uncovered' : 'unknown' }
  }
}

async function readEvidence(directory: string, source: string, digest: string | null, now: number): Promise<Evidence> {
  const [summary, drill, independent] = await Promise.all([
    readReport(directory, `${source}.json`),
    readReport(directory, `${source}.drill.json`),
    readReport(directory, `${source}.watch.json`),
  ])
  let scheduled = unknownEvidence(summary.state === 'uncovered' ? 'uncovered' : 'unknown')
  if (summary.state === 'read') {
    const report = summarySchema.safeParse(summary.value)
    if (report.success && report.data.source === source && report.data.binding_sha256 === digest) {
      const { reported_at, captured_at, outcome, daily, prune, storage, rpo_breached } = report.data
      const measured = Date.parse(reported_at)
      const captured = captured_at === null ? null : Date.parse(captured_at)
      const ageBreached = storage === 'offsite' && captured !== null && now - captured > MAX_RPO_MS
      if (measured <= now && (captured === null || captured <= measured)) {
        scheduled = now - measured > REPORT_MAX_AGE_MS
          ? unknownEvidence('unknown', reported_at)
          : {
              state: 'reported', reported_at, captured_at, outcome, daily, prune, storage,
              rpo_breached: rpo_breached === true || ageBreached ? true : captured === null ? null : rpo_breached,
            }
      }
    }
  }
  const checked = watchReportSchema.safeParse(independent.state === 'read' ? independent.value : null)
  let watch: Evidence['watch'] = null
  if (checked.success && checked.data.source === source && checked.data.binding_sha256 === digest) {
    const { checked_at, status } = checked.data
    const checkedAt = Date.parse(checked_at)
    if (checkedAt <= now) watch = { checked_at, status: now - checkedAt > WATCH_MAX_AGE_MS ? 'unknown' : status }
  }
  const result = drillReportSchema.safeParse(drill.state === 'read' ? drill.value : null)
  if (result.success && result.data.source === source && result.data.binding_sha256 === digest) {
    const { finished_at, captured_at, verified, elapsed_seconds } = result.data
    const finished = Date.parse(finished_at)
    if (finished <= now && (captured_at === null ? !verified : Date.parse(captured_at) <= finished)) {
      return { scheduled, watch, drill: { finished_at, captured_at, verified, elapsed_seconds } }
    }
  }
  return { scheduled, watch, drill: null }
}

type WorkspaceRow = {
  tenant_id: string; tenant_name: string; customer_id: string | null; total: number
  source: string | null; host: string | null; database: string | null; filestore: string | null
  enabled: boolean | null; retired: boolean | null; registry_revision: number | null; snapshot_revision: number | null
  manual_backup_id: string | null; manual_created_at: Date | null
}

export async function listBackupStatus(pool: Pool, options: {
  page: number; directory?: string; registryPath?: string; includeControl: boolean
}) {
  // The vendor reader can see the same workspace inventory as the other vendor
  // read routes. Retired workspaces are excluded, and manual records never join
  // across workspaces or outside a verified shared backup job. A workspace that moved off
  // the shared runtime keeps its binding row but is backed up by its own host: it is not listed.
  const availableTenants = "t.status NOT IN ('deleting','deleted') AND b.retired IS NOT TRUE AND (b.control_tenant_id IS NULL OR t.hosting_model='shared_managed')"
  const offset = (options.page - 1) * BACKUP_STATUS_PAGE_SIZE
  const { rows } = await pool.query<WorkspaceRow>(`
    WITH page AS (
      SELECT t.id AS tenant_id, t.name AS tenant_name, b.tenant_id AS source, b.host, b.database_name AS database,
        b.filestore, b.enabled, b.retired, b.registry_revision::float8 AS registry_revision,
        count(*) OVER()::int AS total
      FROM tenants t LEFT JOIN shared_registry_bindings b ON b.control_tenant_id=t.id
      WHERE ${availableTenants}
      ORDER BY t.name, t.id LIMIT ${BACKUP_STATUS_PAGE_SIZE} OFFSET $1
    )
    SELECT p.*, c.id AS customer_id, s.revision::float8 AS snapshot_revision,
      manual.backup_id AS manual_backup_id, manual.created_at AS manual_created_at
    FROM page p
    LEFT JOIN customers c ON c.tenant_id=p.tenant_id
    LEFT JOIN shared_registry_state s ON s.singleton=true
    LEFT JOIN LATERAL (
      SELECT b.id AS backup_id, b.created_at FROM shared_backups b
      JOIN shared_odoo_backups m ON m.backup_id=b.id
      JOIN shared_jobs j ON j.id=m.job_id AND j.control_tenant_id=p.tenant_id AND j.state='verified'
      WHERE b.control_tenant_id=p.tenant_id AND b.consistency='verified' AND b.purged_at IS NULL
        AND b.tenant_id=p.source AND b.database_name=p.database AND b.filestore=p.filestore
      ORDER BY b.created_at DESC, b.id LIMIT 1
    ) manual ON true
    ORDER BY p.tenant_name, p.tenant_id`, [offset])
  const total = rows[0]?.total ?? (offset
    ? (await pool.query<{ total: number }>(`
        SELECT count(*)::int AS total FROM tenants t
        LEFT JOIN shared_registry_bindings b ON b.control_tenant_id=t.id WHERE ${availableTenants}`)).rows[0]?.total ?? 0
    : 0)
  const directory = await readableReportDir(options.directory)
  // Eligibility comes from the current published snapshot and the database
  // binding together, never from a browser query or from listing report names.
  const registry = directory && options.registryPath ? await readCompletedRegistry(options.registryPath) : null
  const targets = new Map(registry?.targets.map(target => [target.tenantId, target]))
  const now = Date.now()
  const [control, items] = await Promise.all([
    options.includeControl
      ? (directory ? readEvidence(directory, CONTROL_SOURCE, null, now) : { scheduled: unknownEvidence('unknown'), drill: null, watch: null })
      : null,
    Promise.all(rows.map(async row => {
      const { tenant_id, tenant_name, customer_id, source, host, database, filestore, enabled, retired, registry_revision, snapshot_revision } = row
      const target = source === null ? undefined : targets.get(source)
      const eligible = target && source !== CONTROL_SOURCE && !target.retired && retired === false &&
        target.host === host && target.database === database && target.filestore === filestore && target.enabled === enabled &&
        target.registryRevision === registry_revision && registry?.snapshotRevision === snapshot_revision
      const report = eligible && directory
        ? await readEvidence(directory, target.tenantId, createHash('sha256').update([target.tenantId, target.database, target.filestore].join('\n')).digest('hex'), now)
        : { scheduled: unknownEvidence(directory && source === null ? 'uncovered' : 'unknown'), drill: null, watch: null }
      const manual = row.manual_backup_id && row.manual_created_at
        ? { backup_id: row.manual_backup_id, created_at: row.manual_created_at.toISOString() }
        : null
      return { tenant_id, tenant_name, customer_id, ...report, manual }
    })),
  ])
  return backupStatusSchema.parse({ checked_at: new Date(now).toISOString(), control, items, total })
}
