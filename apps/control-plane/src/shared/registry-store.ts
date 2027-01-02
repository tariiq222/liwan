import { hasOpenOrder, isCommercialEnrollmentActor, requireCommercialEnrollmentAuthority, requireCommercialRecoveryOwner } from './commercial-enrollment-authority.js'
import { isTenantDeletionActor, requireTenantDeletionAuthority } from './tenant-deletion-authority.js'
import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { constants } from 'node:fs'
import { lstat, open, readFile } from 'node:fs/promises'
import { withPublicationLock, beginPublication, completePublication } from './registry-publisher.js'
import { prepareCommercialRestorePublication, revalidateCommercialRestorePublication, type CommercialRestoreRunner } from './shared-backup.js'
import { actorHolds, actorLabel } from '../admin-auth/grants.js'
import { executionNamesJob, markFoundingExecutionClosing, readTenantFoundingExecution, requireFoundingExecutionPublication, requireFoundingRegistryPublication, type FoundingExecutionBinding, type FoundingExecutionGrant, type FoundingExecutionPermit } from '../billing-source/founding-execution.js'
import { sameExecutionBinding, sameExecutionGrant } from '../billing-source/founding-execution-wire.js'
import { bindJob } from './provisioning.js'
import { maintenanceOpenSql } from './workspace-maintenance-read.js'

const revision = z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER - 1)
const resource = z.string().regex(/^[a-z][a-z0-9_]{0,62}$/)
export const registryTenantIdSchema = z.string().regex(/^[a-z][a-z0-9_-]{0,62}$/)
export const registryTargetSchema = z.strictObject({
  host: z.string().max(253).regex(/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/),
  tenantId: registryTenantIdSchema, database: resource, filestore: resource,
  enabled: z.boolean(), registryRevision: revision.refine(n => n > 0),
  /** The workspace is being or has been deleted, or its failed setup was cleaned for good. Only the tenant deletion authority and `retireCleanedRoute` publish it; a retired target is never
   * enabled, and a backup capture refuses it. */
  retired: z.boolean().default(false),
}).refine(t => t.database === t.filestore).refine(t => !(t.retired && t.enabled))
type RegistryTarget = z.infer<typeof registryTargetSchema>
/** The registry file the control plane publishes. `snapshot()` builds it and recovery validates the file on disk against it. */
const registrySnapshotSchema = z.strictObject({ schemaVersion: z.literal(1), snapshotRevision: revision, targets: z.array(registryTargetSchema) })
export const registryMutationSchema = z.strictObject({ controlTenantId: z.uuid(), expectedSnapshotRevision: revision, target: registryTargetSchema, reason: z.string().trim().min(3).max(1000) })
export type RegistryActor = { issuer: string; actorUid: number }
// The host operator (the break-glass commands; root on the host can already write the registry file) is recognised two ways,
// and each gate uses exactly one:
// - By object identity, a WeakSet capability no HTTP issuer/UID can forge (`isHostOperator`): registry recovery and a tenant's move.
// - By value (`isHostOperatorIdentity`): only the gates that must accept the actor back from a stored request row, which is
//   `requireJobRequestAuthority` for a shared job's recovery or abandonment, asked for and carried out by the worker.
const hostOperators = new WeakSet<RegistryActor>()
const operatorInstallations = new WeakMap<RegistryActor, string>()
const HOST_OPERATOR_ISSUER = 'operator'
const HOST_OPERATOR_UID = 0
export function hostOperatorActor(installationId?: string): RegistryActor {
  const actor = { issuer: HOST_OPERATOR_ISSUER, actorUid: HOST_OPERATOR_UID }
  hostOperators.add(actor)
  if (installationId) operatorInstallations.set(actor, installationId)
  return actor
}
/** No HTTP actor can carry this identity: they all carry the vendor issuer, which ends in `:vendor-account`. */
export const isHostOperatorIdentity = (actor: RegistryActor): boolean => actor.issuer === HOST_OPERATOR_ISSUER && actor.actorUid === HOST_OPERATOR_UID
const isHostOperator = (actor: RegistryActor) => hostOperators.has(actor)
const recoveryActorLabel = (actor: RegistryActor) => isHostOperator(actor) ? 'operator' : actorLabel(actor)
export class RegistryError extends Error {
  constructor(public code: string, public status = 409) { super(code) }
}
/** The advisory lock every registry publication takes, and that a restore holds
 * while it owns an approved target. One definition: a restore and a publication
 * must contend on the same key. */
export const REGISTRY_ADVISORY_LOCK = 1397969234
const LOCK = REGISTRY_ADVISORY_LOCK
const fields = 'tenant_id AS "tenantId",host,database_name AS database,filestore,enabled,retired,registry_revision::float8 AS "registryRevision"'
async function authorize(client: PoolClient, actor: RegistryActor) {
  if(isCommercialEnrollmentActor(actor)){await requireCommercialEnrollmentAuthority(client,actor);return}
  if (!actor.issuer || !Number.isSafeInteger(actor.actorUid) || actor.actorUid < 1) throw new RegistryError('registry_forbidden', 403)
  if (!await actorHolds(client, actor, ['vendor.tenants.manage'], true)) throw new RegistryError('registry_forbidden', 403)
}
/** The deletion authority checks its own persisted predicate (it needs the tenant, so it cannot ride `authorize`); every other actor takes the vendor grant. */
async function authorizeFor(client: PoolClient, actor: RegistryActor, input: { controlTenantId: string; target: { enabled: boolean; retired: boolean } }) {
  if (!isTenantDeletionActor(actor)) return authorize(client, actor)
  try { await requireTenantDeletionAuthority(client, actor, input.controlTenantId, input.target) } catch { throw new RegistryError('registry_forbidden', 403) }
}
/** A workspace being or already deleted is published only by its deletion authority: nobody else may enable, change or un-retire its target. */
async function requireNotRetiring(client: PoolClient, actor: RegistryActor, controlTenantId: string, previous: { retired: boolean } | null, target: { retired: boolean }) {
  if (isTenantDeletionActor(actor)) return
  const deleting = await client.query(`SELECT 1 FROM tenant_deletion_requests r JOIN customers c ON c.id=r.customer_id WHERE c.tenant_id=$1 AND r.state IN ('deleting','deleted') FOR SHARE OF r`, [controlTenantId])
  if (deleting.rowCount || previous?.retired || target.retired) throw new RegistryError('tenant_retiring')
}
/** First activation must retain both the request actor and publishing actor's
 * current grants. All locks live in the publication transaction, including recovery. */
export async function requireOnboardingPublicationAuthority(client: PoolClient, controlTenantId: string, actor: RegistryActor) {
  const onboarding = await client.query('SELECT issuer,actor_uid,stage FROM shared_onboardings WHERE control_tenant_id=$1 FOR SHARE', [controlTenantId])
  if (!onboarding.rowCount || onboarding.rows[0].stage === 'active') return
  const owner = onboarding.rows[0]
  if (owner.stage !== 'activating') throw new RegistryError('shared_onboarding_readiness_required')
  for (const identity of [actor, {issuer: owner.issuer as string, actorUid: Number(owner.actor_uid)}]) {
    if (isHostOperator(identity)) continue
    if(isCommercialEnrollmentActor(actor) && identity.issuer===actor.issuer && identity.actorUid===actor.actorUid){await requireCommercialEnrollmentAuthority(client,actor,controlTenantId);continue}
    const installationId = operatorInstallations.get(actor)
    if (installationId && identity.issuer === `${installationId}:commercial-fulfillment` && identity.actorUid === 1) {
      try { await requireCommercialRecoveryOwner(client, installationId, controlTenantId) }
      catch (error) {
        if (error instanceof Error && error.message === 'commercial_enrollment_forbidden') throw new RegistryError('shared_onboarding_forbidden', 403)
        throw error
      }
      await requireNotRetiring(client, actor, controlTenantId, null, { retired: false })
      if ((await client.query(`SELECT 1 WHERE ${maintenanceOpenSql('$1')}`, [controlTenantId])).rowCount) throw new RegistryError('workspace_maintenance_open')
      continue
    }
    if (!await actorHolds(client, identity, ['vendor.tenants.manage', 'vendor.operations.run'], true)) throw new RegistryError('shared_onboarding_forbidden', 403)
  }
  const tenant = await client.query("SELECT id FROM tenants WHERE id=$1 AND commercial_mode='saas' AND operations_enabled=true FOR SHARE", [controlTenantId])
  if (!tenant.rowCount) throw new RegistryError('tenant_operations_unavailable')
}
export async function resolveRegistryBinding(client: PoolClient, controlTenantId: string) {
  const result = await client.query(`SELECT ${fields} FROM shared_registry_bindings WHERE control_tenant_id=$1 FOR SHARE`, [controlTenantId])
  if (!result.rowCount) throw new RegistryError('tenant_binding_unavailable', 404)
  const { host: _host, retired, ...binding } = registryTargetSchema.parse(result.rows[0])
  if (retired) throw new RegistryError('tenant_retiring')
  return binding
}
/** What the database says the registry file holds: the workspaces of the shared runtime. One hosted elsewhere keeps its binding row and is left out,
 * so nothing that reads the file routes, upgrades or backs up its old copy. */
async function snapshot(client: PoolClient) {
  const state = await client.query('SELECT revision::float8 AS revision FROM shared_registry_state WHERE singleton=true')
  const targets = await client.query(`SELECT ${fields} FROM shared_registry_bindings JOIN tenants ON tenants.id=control_tenant_id WHERE hosting_model='shared_managed' ORDER BY tenant_id`)
  if (!state.rowCount) throw new RegistryError('registry_state_unavailable', 503)
  // Revision zero / empty targets is a deny-all bootstrap artifact. Runtime
  // readers reject it, but recovery can finish and a new authorized create can proceed.
  return registrySnapshotSchema.parse({ schemaVersion: 1, snapshotRevision: state.rows[0].revision, targets: targets.rows })
}
async function locked<T>(pool: Pool, action: (client: PoolClient) => Promise<T>): Promise<T> {
  const client = await pool.connect()
  let held = false
  let broken = false
  try { await client.query('SELECT pg_advisory_lock($1)', [LOCK]); held = true; return await action(client) }
  catch (error) { try { await client.query('ROLLBACK') } catch { broken = true }; throw error }
  finally {
    if (held) { try { await client.query('SELECT pg_advisory_unlock($1)', [LOCK]) } catch { broken = true } }
    client.release(broken)
  }
}
/** The registry's revision, its row locked to the end of the transaction. */
async function lockedRevision(client: PoolClient): Promise<number | undefined> {
  return (await client.query('SELECT revision::float8 AS revision FROM shared_registry_state WHERE singleton=true FOR UPDATE')).rows[0]?.revision
}
function revisionAfter(current: number): number {
  if (current >= Number.MAX_SAFE_INTEGER - 1) throw new RegistryError('registry_revision_exhausted')
  return current + 1
}
/** The tenant's registry target, its row locked, or null when it has none. */
async function lockedTarget(client: PoolClient, controlTenantId: string): Promise<RegistryTarget | null> {
  const found = await client.query(`SELECT ${fields} FROM shared_registry_bindings WHERE control_tenant_id=$1 FOR UPDATE`, [controlTenantId])
  return found.rowCount ? registryTargetSchema.parse(found.rows[0]) : null
}
type TargetChange = { controlTenantId: string; previous: RegistryTarget | null; target: RegistryTarget; snapshotRevision: number; actor: RegistryActor; reason: string }
/** Every row one publication writes: the binding, its host reservation, the registry's revision and the registry's audit row. */
async function writeTarget(client: PoolClient, { controlTenantId, previous, target, snapshotRevision, actor, reason }: TargetChange) {
  if (previous) {
    await client.query('UPDATE shared_registry_bindings SET host=$1,enabled=$2,registry_revision=$3,retired=$5 WHERE control_tenant_id=$4', [target.host,target.enabled,target.registryRevision,controlTenantId,target.retired])
  } else {
    await client.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision,retired) VALUES($1,$2,$3,$4,$5,$6,$7,$8)', [controlTenantId,target.tenantId,target.host,target.database,target.filestore,target.enabled,target.registryRevision,target.retired])
  }
  await client.query('INSERT INTO shared_registry_hosts(host,control_tenant_id) VALUES($1,$2) ON CONFLICT DO NOTHING', [target.host,controlTenantId])
  await client.query('UPDATE shared_registry_state SET revision=$1 WHERE singleton=true', [snapshotRevision])
  await client.query('INSERT INTO shared_registry_audit(snapshot_revision,control_tenant_id,actor_uid,issuer,reason,before_target,after_target) VALUES($1,$2,$3,$4,$5,$6,$7)', [snapshotRevision,controlTenantId,actor.actorUid,actor.issuer,reason,previous,target])
}
export type FoundingRegistryConfirmation = { permit: FoundingExecutionPermit; confirm: () => Promise<FoundingExecutionPermit>; onPublished: () => Promise<void> }

async function validateMutation(client: PoolClient, actor: RegistryActor, input: z.infer<typeof registryMutationSchema>, commercial: Parameters<typeof revalidateCommercialRestorePublication>[2], confirmation?: FoundingExecutionPermit) {
  await authorizeFor(client, actor, input)
  // Acquire source/onboarding/job/execution authority before the registry binding's write lock.
  if (input.target.enabled) {
    if (confirmation) await requireFoundingExecutionPublication(client, confirmation, confirmation.state === 'delivered')
    else await requireFoundingRegistryPublication(client, input.controlTenantId)
  }
  if (await lockedRevision(client) !== input.expectedSnapshotRevision) throw new RegistryError('registry_revision_conflict')
  const owner = await client.query("SELECT hosting_model FROM tenants WHERE id=$1 AND commercial_mode='saas' FOR SHARE", [input.controlTenantId])
  if (!owner.rowCount) throw new RegistryError('tenant_binding_unavailable', 404)
  if (owner.rows[0].hosting_model !== 'shared_managed') throw new RegistryError('tenant_hosted_elsewhere')
  const previous = await lockedTarget(client, input.controlTenantId)
  const target = input.target
  await requireNotRetiring(client, actor, input.controlTenantId, previous, target)
  if ((await client.query(`SELECT 1 WHERE ${maintenanceOpenSql('$1')}`, [input.controlTenantId])).rowCount) throw new RegistryError('workspace_maintenance_open')
  if (target.enabled) await requireOnboardingPublicationAuthority(client, input.controlTenantId, actor)
  if (previous && (previous.tenantId !== target.tenantId || previous.database !== target.database || previous.filestore !== target.filestore)) throw new RegistryError('tenant_binding_immutable')
  if (confirmation && (!target.enabled || !previous || previous.enabled || target.retired
    || confirmation.binding.control_tenant_id !== input.controlTenantId || confirmation.binding.host !== target.host
    || confirmation.binding.database !== target.database || confirmation.binding.filestore !== target.filestore)) throw new RegistryError('founding_execution_target_mismatch')
  if (target.registryRevision !== (previous?.registryRevision ?? 0) + 1) throw new RegistryError('registry_revision_conflict')
  const reserved = await client.query('SELECT control_tenant_id FROM shared_registry_hosts WHERE host=$1', [target.host])
  if (reserved.rowCount && reserved.rows[0].control_tenant_id !== input.controlTenantId) throw new RegistryError('registry_host_reserved')
  if (!await revalidateCommercialRestorePublication(client, input.controlTenantId, commercial)) throw new RegistryError('commercial_reconciliation_pending')
  return previous
}
/** A publication for another tenant must never replay an unresolved founding enable. Denial is persisted with its own registry revision. */
async function quarantineUnconfirmedRoutes(client: PoolClient, actor: RegistryActor, confirmation?: FoundingExecutionPermit, beforeChange?: (revision: number) => Promise<void>) {
  const enabled = await client.query('SELECT control_tenant_id FROM shared_registry_bindings WHERE enabled=true ORDER BY control_tenant_id')
  for (const row of enabled.rows) {
    try { await requireFoundingRegistryPublication(client, row.control_tenant_id, confirmation?.binding.control_tenant_id === row.control_tenant_id ? confirmation : undefined) }
    catch (error) {
      if (!(error instanceof Error) || !error.message.startsWith('founding_execution_')) throw error
      const previous = await lockedTarget(client, row.control_tenant_id)
      if (previous?.enabled) {
        const revision = await lockedRevision(client)
        if (revision === undefined) throw new RegistryError('registry_state_unavailable', 503)
        const next = revisionAfter(revision)
        await beforeChange?.(next)
        await writeTarget(client, { controlTenantId: row.control_tenant_id, previous,
          target: { ...previous, enabled: false, registryRevision: revisionAfter(previous.registryRevision) }, snapshotRevision: next, actor, reason: 'Hold unconfirmed founding route' })
      }
    }
  }
}
async function assertSnapshotPublication(client: PoolClient, confirmation?: FoundingExecutionPermit) {
  const enabled = await client.query('SELECT control_tenant_id FROM shared_registry_bindings WHERE enabled=true ORDER BY control_tenant_id')
  for (const row of enabled.rows) await requireFoundingRegistryPublication(client, row.control_tenant_id, confirmation?.binding.control_tenant_id === row.control_tenant_id ? confirmation : undefined)
}
/** Keep authority locks until the barrier is cleared. Only filesystem I/O occurs inside this final transaction. */
async function finishPublication(client: PoolClient, path: string, current: Awaited<ReturnType<typeof snapshot>>, confirmation?: FoundingExecutionPermit, revalidate?: () => Promise<void>) {
  await client.query('BEGIN')
  await revalidate?.()
  await assertSnapshotPublication(client, confirmation)
  await completePublication(path, current, () => assertSnapshotPublication(client, confirmation))
  await client.query('COMMIT')
}
/** A failed provisional activation establishes reader denial first, then safely removes every unresolved enable. */
async function denyUnconfirmedPublication(client: PoolClient, path: string) {
  const published = await readCompletedRegistry(path)
  if (!await fileExists(`${path}.pending`)) {
    if (!published || published.snapshotRevision < 1) throw new RegistryError('founding_execution_route_unconfirmed')
    await beginPublication(path, published.snapshotRevision, true)
  }
  await client.query('BEGIN')
  await quarantineUnconfirmedRoutes(client, hostOperatorActor())
  const denied = await snapshot(client)
  if (published && published.snapshotRevision > denied.snapshotRevision) throw new RegistryError('registry_ahead_of_database')
  await client.query('COMMIT')
  await finishPublication(client, path, denied)
}
export async function publishRegistryMutation(pool: Pool, path: string, actor: RegistryActor, value: unknown, options: { runner?: CommercialRestoreRunner; founding?: FoundingRegistryConfirmation } = {}) {
  const input = registryMutationSchema.parse(value)
  return withPublicationLock(path, () => locked(pool, async client => {
    await authorizeFor(client, actor, input)
    if(isCommercialEnrollmentActor(actor))await requireCommercialEnrollmentAuthority(client,actor,input.controlTenantId)
    const commercial = input.target.enabled
      ? await prepareCommercialRestorePublication(pool, client, input.controlTenantId, input.target, options.runner)
      : { ready: true, snapshot: null }
    if (!commercial.ready) throw new RegistryError('commercial_reconciliation_pending')
    let confirmation = options.founding?.permit
    if (options.founding) {
      await client.query('BEGIN')
      await validateMutation(client, actor, input, commercial.snapshot, confirmation)
      await client.query('ROLLBACK')
      // The target is still disabled; this source round trip has no database row transaction.
      confirmation = await options.founding.confirm()
      if (confirmation.state !== 'delivered') throw new RegistryError('founding_execution_unconfirmed')
      const initial = options.founding.permit
      if (!sameExecutionBinding(confirmation.binding, initial.binding) || !sameExecutionGrant(confirmation.grant, initial.grant)) throw new RegistryError('founding_execution_identity')
    }
    await client.query('BEGIN')
    const previous = await validateMutation(client, actor, input, commercial.snapshot, confirmation)
    const next = revisionAfter(input.expectedSnapshotRevision)
    await beginPublication(path, next, !!confirmation)
    await writeTarget(client, { controlTenantId: input.controlTenantId, previous, target: input.target, snapshotRevision: next, actor, reason: input.reason })
    await quarantineUnconfirmedRoutes(client, actor, confirmation)
    await client.query('COMMIT')
    const current = await snapshot(client)
    await finishPublication(client, path, current, confirmation)
    if (options.founding && confirmation) {
      try {
        // Local active finalization and source confirmation share this publication's serialization; no transaction crosses the callback.
        await options.founding.onPublished()
        await client.query('BEGIN')
        await requireFoundingRegistryPublication(client, input.controlTenantId)
        const final = await snapshot(client)
        const published = await readCompletedRegistry(path)
        if (!published || JSON.stringify(final) !== JSON.stringify(current) || JSON.stringify(published) !== JSON.stringify(current)) throw new RegistryError('founding_execution_route_unconfirmed')
        await client.query('COMMIT')
      } catch (error) {
        await client.query('ROLLBACK')
        try {
          // Establish reader denial before any separate connection can wait for authority locks.
          if (!await fileExists(`${path}.pending`)) await beginPublication(path, current.snapshotRevision, true)
          await markFoundingExecutionClosing(pool, confirmation, { preserveConfirmed: true })
          await denyUnconfirmedPublication(client, path)
        } catch (denialError) { throw new AggregateError([error, denialError], 'founding_execution_publication_held') }
        throw error
      }
    }
    return current
  }))
}
/** What a tenant's move writes into the registry, or null when the tenant already is where it should be. */
export type RegistryMove<T> = { result: T; change: { controlTenantId: string; target: RegistryTarget } | null }
/**
 * Publishes one tenant's move onto or off the shared runtime, or the retirement of a cleaned setup's route, for the host operator only. `move` checks the tenant and writes its own
 * rows in the publication's transaction, after the registry's locks; the registry rows follow in the same transaction. The snapshot is
 * built and checked before the barrier is raised, so a refused move and a dry run leave neither a change nor a barrier. A move that
 * finds nothing to change still refuses while the published file is not at the database's revision: `registry-recover` finishes it.
 */
export async function publishTenantMove<T>(pool: Pool, path: string, actor: RegistryActor, input: { reason: string; dryRun: boolean }, move: (client: PoolClient) => Promise<RegistryMove<T>>): Promise<T> {
  if (!isHostOperator(actor)) throw new RegistryError('registry_forbidden', 403)
  return withPublicationLock(path, () => locked(pool, async client => {
    if (await fileExists(`${path}.pending`)) throw new RegistryError('registry_publication_incomplete')
    await client.query('BEGIN')
    const revision = await lockedRevision(client)
    if (revision === undefined) throw new RegistryError('registry_state_unavailable', 503)
    const { result, change } = await move(client)
    if (!change) {
      if (await publishedRevision(path) !== revision) throw new RegistryError('registry_publication_incomplete')
      await client.query('ROLLBACK')
      return result
    }
    const next = revisionAfter(revision)
    if (change.target.enabled) await requireFoundingRegistryPublication(client, change.controlTenantId)
    await writeTarget(client, { ...change, previous: await lockedTarget(client, change.controlTenantId), snapshotRevision: next, actor, reason: input.reason })
    await quarantineUnconfirmedRoutes(client, actor)
    const current = await snapshot(client)
    // Readers refuse a file above revision zero without targets, which would close every host of the shared edge.
    if (!current.targets.length) throw new RegistryError('registry_would_be_empty')
    if (input.dryRun) {
      await client.query('ROLLBACK')
      return result
    }
    await beginPublication(path, next)
    await client.query('COMMIT')
    await finishPublication(client, path, current)
    return result
  }))
}
export async function recoverRegistry(pool: Pool, path: string, actor: RegistryActor, reason: string, confirmation?: FoundingExecutionPermit) {
  z.string().trim().min(3).max(1000).parse(reason)
  return withPublicationLock(path, () => locked(pool, async client => {
    await client.query('BEGIN')
    if (!isHostOperator(actor)) await authorize(client, actor)
    if (confirmation) await requireFoundingExecutionPublication(client, confirmation, true)
    const beforeRevision = await lockedRevision(client)
    if (beforeRevision === undefined) throw new RegistryError('registry_state_unavailable', 503)
    let pending = await fileExists(`${path}.pending`)
    if (confirmation) {
      if (!pending) throw new RegistryError('registry_publication_incomplete')
      const marker = await open(`${path}.pending`, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
      try {
        if (!(await marker.stat()).isFile()) throw new RegistryError('registry_marker_invalid')
        const value = z.strictObject({ snapshotRevision: revision, sourceConfirmationRequired: z.literal(true) }).parse(JSON.parse(await marker.readFile('utf8')))
        if (value.snapshotRevision !== beforeRevision) throw new RegistryError('registry_revision_conflict')
      } finally { await marker.close() }
      const original = (await client.query("SELECT (payload#>>'{binding,registryRevision}')::bigint AS registry_revision FROM shared_jobs WHERE id=$1 AND payload_digest=$2 AND payload->>'operation'='provision'", [confirmation.binding.job_id, confirmation.binding.payload_digest])).rows[0]
      const target = await lockedTarget(client, confirmation.binding.control_tenant_id)
      if (!target?.enabled || target.retired || target.host !== confirmation.binding.host
        || target.database !== confirmation.binding.database || target.filestore !== confirmation.binding.filestore
        || target.registryRevision !== Number(original?.registry_revision) + 1) throw new RegistryError('founding_execution_target_mismatch')
    }
    await quarantineUnconfirmedRoutes(client, actor, confirmation, async next => {
      if (!pending) { await beginPublication(path, next, true); pending = true }
    })
    const activating = await client.query("SELECT o.control_tenant_id FROM shared_onboardings o JOIN shared_registry_bindings b ON b.control_tenant_id=o.control_tenant_id WHERE b.enabled=true AND o.stage<>'active' FOR SHARE OF o")
    for (const row of activating.rows) await requireOnboardingPublicationAuthority(client, row.control_tenant_id, actor)
    const current = await snapshot(client)
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES(gen_random_uuid(),$1,$2,$3,$4,$5)', [recoveryActorLabel(actor),'registry.recovery_requested','shared-registry',reason,{ snapshotRevision: current.snapshotRevision }])
    await client.query('COMMIT')
    // An existing barrier is finished as it stands. Without one, only a missing file or one behind the
    // database may be published over; a file at or above the database revision is never overwritten.
    if (!await fileExists(`${path}.pending`)) await startRecoveryBarrier(path, current.snapshotRevision)
    await finishPublication(client, path, current, confirmation, operatorInstallations.has(actor) ? async () => {
      for (const row of activating.rows) await requireOnboardingPublicationAuthority(client, row.control_tenant_id, actor)
    } : undefined)
    return current
  }))
}
async function fileExists(path: string) {
  try { await lstat(path); return true } catch (error) {
    if ((error as NodeJS.ErrnoException)?.code === 'ENOENT') return false
    throw error
  }
}
const publishedSnapshotSchema = registrySnapshotSchema.refine(f => f.snapshotRevision > 0 || !f.targets.length)

/** Read the registry authority only between completed publications. Readers compare
 * the returned revision with their independently observed database snapshot. */
export async function readCompletedRegistry(path: string) {
  try {
    if (await fileExists(`${path}.pending`)) return null
    const openFile = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
    let snapshot: z.infer<typeof publishedSnapshotSchema>
    try {
      const before = await openFile.stat({ bigint: true })
      if (!before.isFile()) return null
      snapshot = publishedSnapshotSchema.parse(JSON.parse(await openFile.readFile('utf8')))
      const after = await lstat(path, { bigint: true })
      if (before.dev !== after.dev || before.ino !== after.ino || before.ctimeNs !== after.ctimeNs) return null
    } finally {
      await openFile.close()
    }
    if (await fileExists(`${path}.pending`)) return null
    const ids = new Set<string>(), hosts = new Set<string>(), resources = new Set<string>()
    for (const target of snapshot.targets) {
      if (ids.has(target.tenantId) || hosts.has(target.host) || resources.has(target.database)) return null
      ids.add(target.tenantId)
      hosts.add(target.host)
      resources.add(target.database)
    }
    return snapshot
  } catch {
    return null
  }
}
/** The published file's snapshot revision, or null when the file is missing. Anything that is not a regular file holding a valid
 * snapshot is refused, never replaced. Revision 0 without targets is the deny-all bootstrap; the readers (`validateRegistry`
 * in `apps/web/server/utils/tenantRegistry.ts`) accept no revision 0 with targets, so neither does recovery. */
async function publishedRevision(path: string) {
  const unreadable = new RegistryError('registry_file_unreadable')
  try {
    // lstat, not stat: a link, FIFO or device must never be followed or read while both locks are held.
    if (!(await lstat(path)).isFile()) throw unreadable
    const file = publishedSnapshotSchema.parse(JSON.parse(await readFile(path, 'utf8')))
    return file.snapshotRevision
  } catch (error) {
    if ((error as NodeJS.ErrnoException)?.code === 'ENOENT') return null
    throw unreadable
  }
}
/** No barrier exists (the host was rebuilt, or the file was lost): start one and let `completePublication` write the database snapshot. */
async function startRecoveryBarrier(path: string, databaseRevision: number) {
  const published = await publishedRevision(path)
  if (published !== null && published > databaseRevision) throw new RegistryError('registry_ahead_of_database')
  if (published === databaseRevision || databaseRevision < 1) throw new RegistryError('registry_recovery_not_needed')
  await beginPublication(path, databaseRevision)
}

/** The closure service alone owns this transition: an immutable closing execution, never an operator flag, authorizes the exact disabled route. */
export async function withFoundingExecutionDisabledRoute<T>(pool: Pool, path: string,
  identity: { binding: FoundingExecutionBinding; grant?: FoundingExecutionGrant }, action: () => Promise<T>): Promise<T> {
  return withPublicationLock(path, () => locked(pool, async client => {
    const inspect = async () => {
      const execution = await readTenantFoundingExecution(client, identity.binding.control_tenant_id, true)
      if (!execution || !['closing','closed'].includes(execution.state) || !sameExecutionBinding(execution.binding, identity.binding)
        || (identity.grant && (!execution.grant || !sameExecutionGrant(execution.grant, identity.grant)))) throw new RegistryError('founding_execution_identity')
      const target = await lockedTarget(client, identity.binding.control_tenant_id)
      if (!target || target.host !== identity.binding.host || target.database !== identity.binding.database || target.filestore !== identity.binding.filestore) throw new RegistryError('founding_execution_target_mismatch')
      return target
    }
    await client.query('BEGIN')
    const target = await inspect()
    const revision = await lockedRevision(client)
    if (revision === undefined) throw new RegistryError('registry_state_unavailable', 503)
    const actor = hostOperatorActor()
    let pending = await fileExists(`${path}.pending`)
    const ensureBarrier = async (next: number) => {
      if (!pending) { await beginPublication(path, next, true); pending = true }
    }
    if (target.enabled) {
      const next = revisionAfter(revision)
      await ensureBarrier(next)
      await writeTarget(client, { controlTenantId: identity.binding.control_tenant_id, previous: target,
        target: { ...target, enabled: false, registryRevision: revisionAfter(target.registryRevision) }, snapshotRevision: next, actor, reason: 'Disable closing founding execution' })
    }
    await quarantineUnconfirmedRoutes(client, actor, undefined, ensureBarrier)
    const current = await snapshot(client)
    await client.query('COMMIT')
    if (!pending) {
      const completed = await readCompletedRegistry(path)
      if (!completed || JSON.stringify(completed) !== JSON.stringify(current)) {
        const fileRevision = await publishedRevision(path)
        if (fileRevision !== null && fileRevision > current.snapshotRevision) throw new RegistryError('registry_ahead_of_database')
        await ensureBarrier(current.snapshotRevision)
        await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES(gen_random_uuid(),$1,$2,$3,$4,$5)',
          ['operator','registry.closure_recovery_requested',identity.binding.control_tenant_id,'Repair closing route denial',{ snapshotRevision: current.snapshotRevision }])
      }
    }
    if (pending) await finishPublication(client, path, current)
    await client.query('BEGIN')
    const disabled = await inspect()
    if (disabled.enabled) throw new RegistryError('founding_execution_route_enabled')
    const published = await readCompletedRegistry(path)
    const fileTarget = published?.targets.find(row => row.tenantId === disabled.tenantId)
    if (!published || published.snapshotRevision !== current.snapshotRevision || !fileTarget || fileTarget.enabled
      || fileTarget.host !== disabled.host || fileTarget.database !== disabled.database || fileTarget.filestore !== disabled.filestore
      || fileTarget.registryRevision !== disabled.registryRevision) throw new RegistryError('founding_execution_route_unconfirmed')
    await client.query('COMMIT')
    // No row transaction spans the source close. The registry and filesystem locks serialize all publishers.
    return action()
  }))
}

/**
 * Retires the route of a job whose failed setup was cleaned and that will not run again: its database is gone for good, and only a retired
 * target leaves the list that releases and scheduled backups capture. Every condition is read here under the publication's locks: the clean-up
 * of exactly the job's attempt ended `cleaned`, the job was not queued again, the onboarding never became active, the route is the job's own
 * and disabled, the customer has no open order that could still ask for the workspace, and the execution of a founded job is `closed`. Anything else is refused. False when the route is retired already.
 */
export async function retireCleanedRoute(pool: Pool, path: string, controlTenantId: string): Promise<boolean> {
  const refuse = () => { throw new RegistryError('cleaned_route_not_retirable') }
  return publishTenantMove(pool, path, hostOperatorActor(), { reason: 'Retire the route of a cleaned setup', dryRun: false }, async client => {
    const row = (await client.query("SELECT * FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='provision' AND state='needs_intervention' FOR SHARE", [controlTenantId])).rows[0]
    if (!row) return refuse()
    const onboarding = (await client.query(`SELECT o.host,o.founding_sha256 FROM shared_onboardings o JOIN shared_job_recoveries r ON r.job_id=o.job_id
      WHERE o.job_id=$1 AND o.control_tenant_id=$2 AND o.stage IN ('queued','verifying','needs_intervention') AND r.state='cleaned' AND r.clean_up_attempt_id=$3 FOR SHARE`,
    [row.id, controlTenantId, row.attempt_id])).rows[0]
    if (!onboarding || await hasOpenOrder(client, controlTenantId)) return refuse()
    const execution = await readTenantFoundingExecution(client, controlTenantId, true)
    if (execution ? execution.state !== 'closed' || !executionNamesJob(execution.binding, row, onboarding.host) : onboarding.founding_sha256) return refuse()
    const target = await lockedTarget(client, controlTenantId), { binding } = bindJob(row.payload)
    if (!target || target.enabled || target.host !== onboarding.host || target.database !== binding.database || target.filestore !== binding.filestore) return refuse()
    if (target.retired) return { result: false, change: null }
    return { result: true, change: { controlTenantId, target: { ...target, retired: true, registryRevision: revisionAfter(target.registryRevision) } } }
  })
}

/** Source activation recovery uses the same publication serialization while it verifies the existing route and confirms delivery. No row transaction spans action. */
export async function withFoundingPublicationLock<T>(pool: Pool, path: string, action: () => Promise<T>): Promise<T> {
  return withPublicationLock(path, () => locked(pool, async client => {
    try { return await action() }
    catch (error) {
      try { await denyUnconfirmedPublication(client, path) }
      catch (denialError) { throw new AggregateError([error, denialError], 'founding_execution_publication_held') }
      throw error
    }
  }))
}
