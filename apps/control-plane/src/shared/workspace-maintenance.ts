import type { Pool, PoolClient } from 'pg'
import { recordCliAudit } from '../admin-cli/audit.js'
import { sendMissedTrialEnd, type MissedTrialEnd } from '../commercial/trial-checkout.js'
import { PER_TENANT_MS } from '../commercial/usage-collector.js'
import { QUERY_LIMIT_MS } from '../db.js'
import { forgetPushedStatus } from '../entitlements/lifecycle.js'
import { BACKUP_STOP_WAIT_MS, EFFECT_KILL_GRACE_MS } from './effect-channel.js'
import { WORKER_EFFECT_TIMEOUT_MS } from './internal-effect-protocol.js'
import { CAPTURE_HEARTBEAT_MS } from './odoo-adapter.js'
import { hostOperatorActor, publishTenantMove, RegistryError, registryTargetSchema, type RegistryMove } from './registry-store.js'
import { BINDING_USABLE, HOSTED_HERE, JOB_NEEDS_INTERVENTION, JOB_WAITING, lockedFacts, NO_OPEN_DELETION, NOT_RETIRING, requireAll, STATUS_PUSH_RUNNING, STORAGE_RUN_OPEN, TENANT_ACTIVE, type Check, type Facts } from './tenant-move.js'
import { DELETION_HEARTBEAT_MS } from './tenant-deletion-effects-runner.js'
import { TENANT_STATUS_TIMEOUT_MS } from './tenant-status-runner.js'

// `workspace-maintenance` closes ONE workspace so that its database can be switched to a restored copy, and opens it again. Closed means its route is
// published disabled: the edge refuses its host, and every dispatcher here already leaves a workspace without an enabled binding alone. Work asked for
// meanwhile waits where it was asked for and becomes a job after the workspace is open again.

export type MaintenanceEnd = 'restored' | 'reopened'
type OpenMaintenance = { id: string; operator: string; reason: string; opened_at: Date }
/** `standing` is the maintenance that is open now: this command's own, or with `unchanged` the one that already stood. */
export type ClosingResult = { result: 'closed' | 'unchanged'; standing: OpenMaintenance }
export type OpeningResult = { result: 'opened' | 'unchanged'; trialEnd: MissedTrialEnd | null }
type Request = { tenantId: string; operator: string; reason: string; dryRun: boolean }

/** What must hold for a workspace to be closed, in this order: nothing may be acting on it, and its route must be one `--off` may open again. */
const MAY_CLOSE: readonly Check[] = [NO_OPEN_DELETION, NOT_RETIRING, TENANT_ACTIVE, BINDING_USABLE, JOB_WAITING, JOB_NEEDS_INTERVENTION, STATUS_PUSH_RUNNING, STORAGE_RUN_OPEN]

/** A lock another transaction holds is not waited for longer than this. It is far below PostgreSQL's `deadlock_timeout` (1 s). */
const LOCK_WAIT_MS = 100
/**
 * How long each effect can still run in a workspace that nothing here shows as busy any more, from the last query that let it go on. The database shows an
 * effect only by what its starter holds, and the effect outlives that: a lost connection drops a lock, a lease ends, a request is withdrawn. A job, a storage
 * run and the publication of a restored copy keep their row until their effect is over, so they are refused above and have no tail longer than these.
 */
const EFFECT_TAILS_MS = {
  adminPassword: WORKER_EFFECT_TIMEOUT_MS + EFFECT_KILL_GRACE_MS,
  statusPush: TENANT_STATUS_TIMEOUT_MS + EFFECT_KILL_GRACE_MS,
  usageObservation: PER_TENANT_MS + EFFECT_KILL_GRACE_MS,
  /** A withdrawn deletion's preflight, stopped by the first heartbeat whose check fails. */
  deletionPreflight: DELETION_HEARTBEAT_MS + QUERY_LIMIT_MS + EFFECT_KILL_GRACE_MS,
  /** An on-demand backup whose lease is over: its heartbeat sees that without asking the database. */
  capture: CAPTURE_HEARTBEAT_MS + BACKUP_STOP_WAIT_MS,
}
/** From the start of a maintenance until no effect behind a live gate can still run in the workspace. An effect may start one query after it saw the route open. */
export const EFFECTS_OVER_AFTER_SECONDS = Math.ceil((QUERY_LIMIT_MS + Math.max(...Object.values(EFFECT_TAILS_MS))) / 1000)

/** `lock_not_available` and `deadlock_detected`. */
const LOST_LOCK = ['55P03', '40P01']

/**
 * Publishes one change of the workspace's route as a tenant's move. The claim of a job takes the tenant's job lock and then its row, the reverse of
 * `lockedFacts`, and a deadlock would end the worker: this side gives up first, with nothing written.
 */
async function publish<T>(pool: Pool, registryPath: string, input: Request, move: (client: PoolClient, facts: Facts) => Promise<RegistryMove<T>>): Promise<T> {
  try {
    return await publishTenantMove(pool, registryPath, hostOperatorActor(), input, async client => {
      await client.query(`SET LOCAL lock_timeout='${LOCK_WAIT_MS}ms'`)
      return move(client, await lockedFacts(client, input.tenantId))
    })
  } catch (error) {
    if (LOST_LOCK.includes(String((error as { code?: unknown } | null)?.code))) throw new RegistryError('tenant_busy')
    throw error
  }
}

const openMaintenanceOf = async (client: PoolClient, tenantId: string): Promise<OpenMaintenance | undefined> =>
  (await client.query('SELECT id,operator,reason,opened_at FROM workspace_maintenance WHERE control_tenant_id=$1 AND closed_at IS NULL', [tenantId])).rows[0]

/**
 * Whether an administrator's password is being set in the workspace: accepting an invitation holds the invitation's row while the effect runs. The rows are
 * locked here to the commit, so an acceptance that starts meanwhile waits and then finds the route closed.
 */
async function adminPasswordRunning(client: PoolClient, tenantId: string): Promise<boolean> {
  return (await client.query(`SELECT count(*) > (SELECT count(*) FROM (SELECT 1 FROM admin_invitations WHERE tenant_id=$1 FOR UPDATE SKIP LOCKED) free) AS running
    FROM admin_invitations WHERE tenant_id=$1`, [tenantId])).rows[0].running
}

const routeTo = (tenantId: string, facts: Facts, enabled: boolean) => ({ controlTenantId: tenantId, target: registryTargetSchema.parse({ host: facts.host, tenantId: facts.tenant_id,
  database: facts.database_name, filestore: facts.database_name, enabled, registryRevision: facts.registry_revision! + 1 }) })

/** Closes the workspace; one that is closed already is left as it is. Its database is not free yet: `effectsOver` says when. */
export function openMaintenance(pool: Pool, registryPath: string, input: Request & { artifactAt: string | null }): Promise<ClosingResult> {
  const { tenantId, operator, reason, artifactAt } = input
  return publish<ClosingResult>(pool, registryPath, input, async (client, facts) => {
    requireAll([HOSTED_HERE], facts)
    const standing = await openMaintenanceOf(client, tenantId)
    if (standing) return { result: { result: 'unchanged', standing }, change: null }
    requireAll(MAY_CLOSE, facts)
    if (await adminPasswordRunning(client, tenantId)) throw new RegistryError('tenant_admin_password_running')
    const opened: OpenMaintenance = (await client.query('INSERT INTO workspace_maintenance(control_tenant_id,operator,reason,artifact_at) VALUES($1,$2,$3,$4) RETURNING id,operator,reason,opened_at', [tenantId, operator, reason, artifactAt])).rows[0]
    await recordCliAudit(client, input, { action: 'workspace_maintenance.opened', subject: tenantId, metadata: { maintenance_id: opened.id, artifact_at: artifactAt } })
    return { result: { result: 'closed', standing: opened }, change: routeTo(tenantId, facts, false) }
  })
}

/**
 * Returns once no effect that started before this maintenance can still run in the workspace, by the database's clock, so a repeat waits only for what is left.
 * `wait` sleeps; no connection, transaction or lock is held meanwhile. Throws `workspace_maintenance_ended` when the maintenance is no longer open.
 */
export async function effectsOver(pool: Pool, maintenanceId: string, wait: (seconds: number) => Promise<void>): Promise<void> {
  for (;;) {
    const row = (await pool.query(`SELECT ceil(extract(epoch FROM opened_at + make_interval(secs => $2) - clock_timestamp()))::int AS seconds_left
      FROM workspace_maintenance WHERE id=$1 AND closed_at IS NULL`, [maintenanceId, EFFECTS_OVER_AFTER_SECONDS])).rows[0]
    if (!row) throw new RegistryError('workspace_maintenance_ended')
    if (row.seconds_left <= 0) return
    await wait(row.seconds_left)
  }
}

/**
 * Opens the workspace again and has its status asserted again, because its database may be another one now. A workspace with no open maintenance is left as
 * it is: a route someone else closed is not opened here. `trialEnd` says what became of a trial deadline a maintenance kept back; a repeat sends it too, when
 * the command that closed the maintenance died before it could, and otherwise changes nothing.
 */
export async function closeMaintenance(pool: Pool, registryPath: string, input: Request & { outcome: MaintenanceEnd }): Promise<OpeningResult> {
  const { tenantId, outcome, dryRun } = input
  const result = await publish<'opened' | 'unchanged'>(pool, registryPath, input, async (client, facts) => {
    const standing = await openMaintenanceOf(client, tenantId)
    if (!standing) return { result: 'unchanged', change: null }
    requireAll([NOT_RETIRING], facts)
    await client.query('UPDATE workspace_maintenance SET closed_at=GREATEST(now(),opened_at),outcome=$2 WHERE id=$1', [standing.id, outcome])
    await forgetPushedStatus(client, tenantId)
    await recordCliAudit(client, input, { action: 'workspace_maintenance.closed', subject: tenantId, metadata: { maintenance_id: standing.id, outcome } })
    return { result: 'opened', change: routeTo(tenantId, facts, true) }
  })
  return { result, trialEnd: dryRun ? null : await sendMissedTrialEnd(pool, tenantId) }
}
