import { createHash } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { canonicalJson } from '@liwan/commercial-contracts'
import { sharedReconfigureJobSchema } from '@liwan/commercial-contracts/shared'
import { recordCliAudit } from '../admin-cli/audit.js'
import { OPEN_DELETION_STATES } from '../commercial/tenant-deletion-read.js'
import { transaction } from '../db.js'
import { declareWriter, onSharedRuntime } from '../entitlements/source.js'
import { insertRelease, markApplied, releaseOf, type ReleaseEntitlement } from '../entitlements/store.js'
import { lockTenantJobs } from './job-store.js'
import { hostOperatorActor, publishTenantMove, RegistryError, registryTargetSchema } from './registry-store.js'
import { maintenanceOpenSql } from './workspace-maintenance-read.js'

// A workspace moves to a control plane of its own in three commands: `tenant-export` reads it here, `tenant-adopt` records it there, and
// `tenant-hosting` stops this control plane from serving it (or takes it back). They write control records only: the workspace's database,
// files and bucket are moved by the backup tools.

export const MAX_EXPORT_BYTES = 1024 * 1024
const MAX_COVERAGE_REVISION = 2 ** 31 - 2

/** What the adopting control plane needs to deliver to the restored workspace, and nothing else: no customer, administrator, storage record or secret. */
const tenantExportSchema = z.strictObject({
  format: z.literal('liwan-tenant-move'),
  version: z.literal(1),
  tenant: z.strictObject({ id: z.uuid(), name: z.string().min(1) }),
  binding: z.strictObject({ tenant_id: registryTargetSchema.shape.tenantId, host: registryTargetSchema.shape.host, database: z.string().regex(/^liwan_scratch_[a-f0-9]{32}$/) }),
  release: z.strictObject({ id: z.uuid(), revision_id: z.uuid(), entitlement: sharedReconfigureJobSchema.shape.authority.shape.entitlement }),
  // The workspace refuses a delivery whose coverage revision is not above the last one it saw.
  coverage_revision: z.number().int().nonnegative().max(MAX_COVERAGE_REVISION),
})
export type TenantExport = z.infer<typeof tenantExportSchema>

const sha256Of = (bytes: string | Buffer): string => createHash('sha256').update(bytes).digest('hex')
/** The export as `tenant-export` prints it, one line; its keys are sorted, so the same workspace always gives the same bytes. */
export const exportLine = (exported: TenantExport): string => canonicalJson(exported)
/** The hash of the exported file: the printed line and its line feed. */
const exportSha256 = (exported: TenantExport): string => sha256Of(`${exportLine(exported)}\n`)

/** The export in a file, once its exact bytes match the hash the operator took where it was written. */
export function parseExport(bytes: Buffer, sha256: string): TenantExport {
  if (sha256Of(bytes) !== sha256) throw new RegistryError('export_digest_mismatch')
  let value: unknown
  try { value = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) } catch { throw new RegistryError('export_invalid') }
  return validExport(value)
}
function validExport(value: unknown): TenantExport {
  const parsed = tenantExportSchema.safeParse(value)
  if (!parsed.success) throw new RegistryError('export_invalid')
  return parsed.data
}

/** Everything that decides whether a workspace may move or be closed for maintenance, read in one statement. The binding's, the state's and the release's columns are null when it has none. */
export type Facts = {
  name: string; commercial_mode: string; hosting_model: string; status: string; operations_enabled: boolean
  tenant_id: string | null; host: string | null; database_name: string | null; enabled: boolean | null; retired: boolean | null; registry_revision: number | null
  source: string | null; entitlement_status: string | null; suspension_reason: string | null; status_pushed: string | null; suspension_reason_pushed: string | null; coverage_revision: number | null
  release_id: string | null; revision_id: string | null; entitlement: ReleaseEntitlement | null
  release_delivered: boolean; deletion_open: boolean; maintenance_open: boolean; job_waiting: boolean; job_stuck: boolean; storage_due: boolean; push_running: boolean
}
const FACTS_SQL = `SELECT t.name,t.commercial_mode,t.hosting_model,t.status,t.operations_enabled,
    b.tenant_id,b.host,b.database_name,b.enabled,b.retired,b.registry_revision::float8 AS registry_revision,
    s.source,s.status AS entitlement_status,s.suspension_reason,s.status_pushed,s.suspension_reason_pushed,s.coverage_revision,
    r.id AS release_id,r.revision_id,r.entitlement,
    (COALESCE(r.source='manual' AND r.authorized,false) AND NOT EXISTS (SELECT 1 FROM entitlement_releases w
      WHERE w.control_tenant_id=t.id AND w.source='manual' AND w.authorized AND w.applied_at IS NULL)) AS release_delivered,
    EXISTS (SELECT 1 FROM customers c JOIN tenant_deletion_requests d ON d.customer_id=c.id WHERE c.tenant_id=t.id AND d.state=ANY($2::text[])) AS deletion_open,
    ${maintenanceOpenSql('t.id')} AS maintenance_open,
    (EXISTS (SELECT 1 FROM shared_jobs j WHERE j.control_tenant_id=t.id AND j.state IN ('queued','running'))
      OR EXISTS (SELECT 1 FROM shared_restore_publications p WHERE p.control_tenant_id=t.id AND p.status='queued')) AS job_waiting,
    EXISTS (SELECT 1 FROM shared_jobs j WHERE j.control_tenant_id=t.id AND j.state='needs_intervention') AS job_stuck,
    EXISTS (SELECT 1 FROM tenant_storage o WHERE o.control_tenant_id=t.id AND o.next_run_at IS NOT NULL) AS storage_due
  FROM tenants t
    LEFT JOIN shared_registry_bindings b ON b.control_tenant_id=t.id
    LEFT JOIN entitlement_state s ON s.control_tenant_id=t.id
    LEFT JOIN entitlement_releases r ON r.id=s.applied_release_id
  WHERE t.id=$1`

/** Takes the tenant's status-push lock (the key `pushUnderLock` holds while its effect runs) to the end of the transaction, or answers that a push is running. */
async function statusPushRunning(client: PoolClient, tenantId: string): Promise<boolean> {
  return (await client.query('SELECT pg_try_advisory_xact_lock(hashtextextended($1,0)) AS taken', [`tenant-status:${tenantId}`])).rows[0].taken !== true
}
async function readFacts(client: PoolClient, tenantId: string, pushRunning: boolean): Promise<Facts> {
  const facts = (await client.query(FACTS_SQL, [tenantId, OPEN_DELETION_STATES])).rows[0]
  if (!facts) throw new RegistryError('tenant_not_found', 404)
  return { ...facts, push_running: pushRunning }
}

/** One condition of a move: `code` is the refusal when `refuses` holds. */
export type Check = { code: string; refuses: (facts: Facts) => boolean }
const NO_OPEN_MAINTENANCE: Check = { code: 'workspace_maintenance_open', refuses: f => f.maintenance_open }
export const NO_OPEN_DELETION: Check = { code: 'workspace_deletion_open', refuses: f => f.deletion_open }
export const HOSTED_HERE: Check = { code: 'tenant_hosted_elsewhere', refuses: f => !onSharedRuntime(f.hosting_model) }
export const TENANT_ACTIVE: Check = { code: 'tenant_not_active', refuses: f => f.commercial_mode !== 'saas' || f.status !== 'active' }
export const NOT_RETIRING: Check = { code: 'tenant_retiring', refuses: f => f.retired === true }
export const BINDING_USABLE: Check = { code: 'tenant_binding_unavailable', refuses: f => !f.enabled || f.retired === true }
export const JOB_WAITING: Check = { code: 'tenant_job_open', refuses: f => f.job_waiting }
export const JOB_NEEDS_INTERVENTION: Check = { code: 'tenant_job_needs_intervention', refuses: f => f.job_stuck }
export const STORAGE_RUN_OPEN: Check = { code: 'tenant_storage_run_open', refuses: f => f.storage_due }
export const STATUS_PUSH_RUNNING: Check = { code: 'tenant_status_push_running', refuses: f => f.push_running }
const MANUAL_SOURCE: Check = { code: 'tenant_source_not_manual', refuses: f => f.source !== 'manual' }
/** The vendor's full lockout, confirmed by the workspace itself: nobody works in the copy that is being moved. */
const SUSPENSION_CONFIRMED: Check = { code: 'tenant_suspension_unconfirmed',
  refuses: f => [f.entitlement_status, f.status_pushed].some(status => status !== 'suspended') || [f.suspension_reason, f.suspension_reason_pushed].some(reason => reason !== 'vendor') }
/** What a workspace must satisfy to leave this control plane; the export and `tenant-hosting --to dedicated` share it. */
const MAY_LEAVE: readonly Check[] = [
  NO_OPEN_MAINTENANCE,
  HOSTED_HERE,
  TENANT_ACTIVE,
  { code: 'tenant_operations_unavailable', refuses: f => !f.operations_enabled },
  BINDING_USABLE,
  NO_OPEN_DELETION,
  MANUAL_SOURCE,
  { code: 'tenant_release_not_applied', refuses: f => !f.release_delivered },
  SUSPENSION_CONFIRMED,
  { code: 'tenant_job_open', refuses: f => f.job_waiting || f.job_stuck || f.storage_due },
  STATUS_PUSH_RUNNING,
]
const MAY_RETURN: readonly Check[] = [NO_OPEN_DELETION, MANUAL_SOURCE, SUSPENSION_CONFIRMED]

export function requireAll(checks: readonly Check[], facts: Facts): void {
  const refused = checks.find(check => check.refuses(facts))
  if (refused) throw new RegistryError(refused.code)
}
/** The export of a workspace that may leave. */
function exportOf(tenantId: string, facts: Facts): TenantExport {
  requireAll(MAY_LEAVE, facts)
  return validExport({
    format: 'liwan-tenant-move', version: 1,
    tenant: { id: tenantId, name: facts.name },
    binding: { tenant_id: facts.tenant_id, host: facts.host, database: facts.database_name },
    release: { id: facts.release_id, revision_id: facts.revision_id, entitlement: facts.entitlement },
    coverage_revision: facts.coverage_revision,
  })
}

/** Reads the export of a workspace. It writes nothing; the two locks keep a job or a status push from starting while it reads. */
export function exportTenant(pool: Pool, tenantId: string): Promise<TenantExport> {
  return transaction(pool, async client => {
    await client.query('SET TRANSACTION READ ONLY')
    await lockTenantJobs(client, tenantId)
    const pushRunning = await statusPushRunning(client, tenantId)
    return exportOf(tenantId, await readFacts(client, tenantId, pushRunning))
  })
}

/** Who moves the workspace and why; a dry run does every check and write, then rolls them back. */
type MoveRequest = { operator: string; reason: string; dryRun: boolean }
export type MoveOutcome = 'moved' | 'unchanged'

/** True when the workspace was adopted from this very export. A workspace of that id that came from anywhere else is refused. */
async function alreadyAdopted(client: PoolClient, tenantId: string, sha256: string): Promise<boolean> {
  if (!(await client.query('SELECT 1 FROM tenants WHERE id=$1', [tenantId])).rowCount) return false
  const adopted = (await client.query("SELECT metadata->>'export_sha256' AS sha256 FROM audit_events WHERE action='tenant.adopted' AND subject=$1", [tenantId])).rows[0]
  if (!adopted) throw new RegistryError('tenant_id_taken')
  if (adopted.sha256 !== sha256) throw new RegistryError('tenant_adopted_from_another_export')
  return true
}

const inventoryTarget = (tenantSlug: string) => `shared-${tenantSlug}`
const hostLabel = (host: string) => host.split('.')[0]!

/** Refuses an export whose names another workspace, an onboarding or a restore holds here. */
async function requireNamesFree(client: PoolClient, { binding, release }: TenantExport): Promise<void> {
  const { taken } = (await client.query(`SELECT (EXISTS (SELECT 1 FROM shared_registry_bindings WHERE tenant_id=$1 OR host=$2 OR database_name=$3)
    OR EXISTS (SELECT 1 FROM shared_registry_hosts WHERE host=$2)
    OR EXISTS (SELECT 1 FROM shared_onboardings WHERE tenant_slug=$1 OR host=$2 OR database_name=$3)
    OR EXISTS (SELECT 1 FROM shared_restore_approvals WHERE target_database=$3)
    OR EXISTS (SELECT 1 FROM shared_odoo_restore_targets WHERE target_database=$3)
    OR EXISTS (SELECT 1 FROM workspace_slugs WHERE slug=$4)
    OR EXISTS (SELECT 1 FROM tenants WHERE inventory_target=$5)) AS taken`,
  [binding.tenant_id, binding.host, binding.database, hostLabel(binding.host), inventoryTarget(binding.tenant_id)])).rows[0]
  if (taken) throw new RegistryError('tenant_binding_taken')
  if (await releaseOf(client, release.id)) throw new RegistryError('release_id_taken')
}

/** The workspace as it left: fed by the team, on its applied release, and suspended by the vendor with nothing to push. */
async function insertAdopted(client: PoolClient, { tenant, binding, release, coverage_revision }: TenantExport): Promise<void> {
  await client.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,$2,'saas','shared_managed',$3,true,'active')",
    [tenant.id, tenant.name, inventoryTarget(binding.tenant_id)])
  await client.query("INSERT INTO workspace_slugs(slug,state) VALUES($1,'active')", [hostLabel(binding.host)])
  await declareWriter(client, 'manual')
  await client.query(`INSERT INTO entitlement_state(control_tenant_id,source,status,suspension_reason,status_pushed,suspension_reason_pushed,coverage_revision)
    VALUES($1,'manual','suspended','vendor','suspended','vendor',$2)`, [tenant.id, coverage_revision])
  await insertRelease(client, { id: release.id, tenantId: tenant.id, source: 'manual', revisionId: release.revision_id, entitlement: release.entitlement })
  await markApplied(client, release.id)
}

/** Records an exported workspace in this control plane and publishes its route. A second run with the same file changes nothing, whatever became of the workspace since. */
export function adoptTenant(pool: Pool, registryPath: string, input: MoveRequest & { exported: TenantExport; sha256: string }): Promise<MoveOutcome> {
  const { exported, sha256 } = input
  const { tenant, binding } = exported
  return publishTenantMove<MoveOutcome>(pool, registryPath, hostOperatorActor(), input, async client => {
    if (await alreadyAdopted(client, tenant.id, sha256)) return { result: 'unchanged', change: null }
    await requireNamesFree(client, exported)
    await insertAdopted(client, exported)
    await recordCliAudit(client, input, { action: 'tenant.adopted', subject: tenant.id, metadata: { export_sha256: sha256 } })
    const target = { host: binding.host, tenantId: binding.tenant_id, database: binding.database, filestore: binding.database, enabled: true, retired: false, registryRevision: 1 }
    return { result: 'moved', change: { controlTenantId: tenant.id, target } }
  })
}

export type Hosting = 'dedicated' | 'shared'

/** Where the workspace is hosted, by its hosting model and its binding together: any other pair is refused, never repaired. */
function hostingOf(facts: Facts): Hosting {
  if (facts.enabled === null) throw new RegistryError('tenant_binding_unavailable')
  if (onSharedRuntime(facts.hosting_model) && facts.enabled) return 'shared'
  if (facts.hosting_model === 'dedicated_managed' && !facts.enabled && !facts.retired) return 'dedicated'
  throw new RegistryError('tenant_hosting_inconsistent')
}

/**
 * The facts with every row that decides them locked. The tenant row takes the weaker lock its own update takes, because a grant holds the key
 * share of a foreign key on it. A grant takes the entitlement state before the tenant's job lock and an enqueue the tenant row before it, and so
 * does this; the claim of a queued job takes the job lock first and then the tenant row, so the two can deadlock. PostgreSQL then aborts one of
 * them with nothing written (the publication barrier comes later): run the command again. `workspace-maintenance` waits only
 * briefly for each lock, so it is always the one that gives up. The storage row comes last: a writer of it waits for no other row here, and a
 * claim skips it while it is held.
 */
export async function lockedFacts(client: PoolClient, tenantId: string): Promise<Facts> {
  await client.query('SELECT 1 FROM tenants WHERE id=$1 FOR NO KEY UPDATE', [tenantId])
  await client.query('SELECT 1 FROM customers WHERE tenant_id=$1 FOR UPDATE', [tenantId])
  await client.query('SELECT 1 FROM entitlement_state WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])
  await lockTenantJobs(client, tenantId)
  const pushRunning = await statusPushRunning(client, tenantId)
  await client.query('SELECT 1 FROM shared_registry_bindings WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])
  await client.query('SELECT 1 FROM tenant_storage WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])
  return readFacts(client, tenantId, pushRunning)
}

/**
 * Hands a workspace over to its own host (`dedicated`: its route is disabled and leaves the registry, and nothing here acts on it any more) or
 * takes it back (`shared`). Nothing about the workspace is stored for the way back: its entitlement and its suspension stay as they were.
 */
export function changeHosting(pool: Pool, registryPath: string, input: MoveRequest & { tenantId: string; to: Hosting }): Promise<MoveOutcome> {
  const { tenantId, to } = input
  return publishTenantMove<MoveOutcome>(pool, registryPath, hostOperatorActor(), input, async client => {
    const facts = await lockedFacts(client, tenantId)
    requireAll([NO_OPEN_MAINTENANCE], facts)
    const from = hostingOf(facts)
    if (from === to) return { result: 'unchanged', change: null }
    // The hash ties the hand-over to the export the other control plane adopted.
    const metadata = to === 'dedicated' ? { from, to, export_sha256: exportSha256(exportOf(tenantId, facts)) } : { from, to }
    if (to === 'shared') requireAll(MAY_RETURN, facts)
    await client.query('UPDATE tenants SET hosting_model=$2 WHERE id=$1', [tenantId, `${to}_managed`])
    await recordCliAudit(client, input, { action: 'tenant.hosting_changed', subject: tenantId, metadata })
    const target = registryTargetSchema.parse({ host: facts.host, tenantId: facts.tenant_id, database: facts.database_name, filestore: facts.database_name, enabled: to === 'shared', registryRevision: facts.registry_revision! + 1 })
    return { result: 'moved', change: { controlTenantId: tenantId, target } }
  })
}
