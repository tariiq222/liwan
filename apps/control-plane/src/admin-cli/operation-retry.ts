import { isRecoverableOperation, requestSharedJobRecovery, UnsupportedRecoveryOperation } from '../shared/job-recovery.js'
import { requireJobRequestAuthority } from '../shared/job-store.js'
import { findOperation } from '../shared/operation-target.js'
import { hostOperatorActor } from '../shared/registry-store.js'
import { transaction } from '../db.js'
import { parseArgs, uuid, type CliCommand } from './args.js'

/**
 * `operation-retry <operation-id> --reason ...`: asks for a stuck shared job to be reconciled by observation
 * (`requestSharedJobRecovery`; the worker never re-executes it). Legacy operations cannot be retried from the host.
 */
export const operationRetry: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: ['operation-id'] })
  const id = uuid(parsed.positional[0])
  const target = await findOperation(pool, id)
  if (!target) throw new Error('operation not found')
  if (target.kind === 'legacy') throw new Error('legacy operations cannot be retried from the host; retry shared jobs only')
  if (target.state !== 'needs_intervention') throw new Error(`shared job is ${target.state}; only a job in needs_intervention can be retried`)
  if (!isRecoverableOperation(target.operation)) throw new Error(new UnsupportedRecoveryOperation(target.operation).detail)
  if (parsed.dryRun) {
    await transaction(pool, client => requireJobRequestAuthority(client, target.tenantId, hostOperatorActor()))
    const pending = await pool.query("SELECT 1 FROM shared_job_recoveries WHERE job_id=$1 AND state='pending'", [id])
    out(pending.rowCount ? `dry run: recovery of shared job ${id} is already requested` : `dry run: would request recovery of shared job ${id}`)
    return
  }
  const result = await requestSharedJobRecovery(pool, target.tenantId, id, hostOperatorActor(), parsed.reason, parsed.operator)
  if (result.replay) { out(`already requested: recovery of shared job ${id}`); return }
  out(`retry queued: recovery of shared job ${id} requested`)
}
