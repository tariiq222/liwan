import { isRecoverableOperation, requestProvisionCleanUp, requestSharedJobRecovery, UnsupportedRecoveryOperation } from '../shared/job-recovery.js'
import { findOperation } from '../shared/operation-target.js'
import { hostOperatorActor } from '../shared/registry-store.js'
import { parseArgs, uuid, type CliCommand } from './args.js'

/**
 * `operation-retry <operation-id> --reason ...`: asks for a stuck shared job to be reconciled by observation
 * (`requestSharedJobRecovery`; the worker never re-executes it). A stopped delivery of the billing source is settled the same way;
 * one that cannot be settled now is refused with the code of the reason. Legacy operations cannot be retried from the host.
 *
 * `--clean-up --confirm <operation-id>` is for a provision that failed half-way (`requestProvisionCleanUp`): the worker removes what that attempt
 * left on its host and queues the same job again, unless a Liwan subscription founded it or its order no longer allows it. A job already cleaned
 * answers `shared_job_cleaned` to either form.
 */
export const operationRetry: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: ['operation-id'], options: ['confirm'], switches: ['clean-up'] })
  const id = uuid(parsed.positional[0]), cleanUp = parsed.switches.has('clean-up')
  if (cleanUp && parsed.options.confirm !== id) throw new Error('--confirm must repeat the operation id')
  if (!cleanUp && parsed.options.confirm !== undefined) throw new Error('--confirm is for --clean-up only')
  const target = await findOperation(pool, id)
  if (!target) throw new Error('operation not found')
  if (target.kind === 'legacy') throw new Error('legacy operations cannot be retried from the host; retry shared jobs only')
  if (target.state !== 'needs_intervention') throw new Error(`shared job is ${target.state}; only a job in needs_intervention can be retried`)
  const settles = target.operation === 'reconfigure' && !cleanUp
  if (!settles && !isRecoverableOperation(target.operation)) throw new Error(new UnsupportedRecoveryOperation(target.operation).detail)
  if (cleanUp) {
    const asked = await requestProvisionCleanUp(pool, { jobId: id, actor: hostOperatorActor(), reason: parsed.reason, auditActor: parsed.operator, dryRun: parsed.dryRun })
    const then = asked.outcome === 'requeued' ? 'queued again' : `not queued again, because ${asked.founded ? 'a subscription founded it' : 'its order no longer allows it'}`
    if (asked.replay) out(`${parsed.dryRun ? 'dry run: ' : ''}clean-up of shared job ${id} is already requested`)
    else out(`${parsed.dryRun ? 'dry run: would request the clean-up' : 'clean-up requested'}: shared job ${id} will be cleaned and ${then}`)
    return
  }
  const result = await requestSharedJobRecovery(pool, target.tenantId, id, hostOperatorActor(), parsed.reason, parsed.operator, parsed.dryRun)
    .catch((error: unknown) => { throw error instanceof UnsupportedRecoveryOperation ? new Error(error.detail) : error })
  if (parsed.dryRun) {
    out(result.replay ? `dry run: recovery of shared job ${id} is already requested` : `dry run: would request recovery of shared job ${id}`)
    return
  }
  if (result.replay) { out(`already requested: recovery of shared job ${id}`); return }
  out(`retry queued: recovery of shared job ${id} requested`)
}
