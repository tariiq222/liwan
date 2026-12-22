import { requestSharedJobAbandon, isAbandonableOperation, UnsupportedAbandonOperation } from '../shared/job-abandon.js'
import { requireJobAuthority } from '../shared/job-store.js'
import { hostOperatorActor } from '../shared/registry-store.js'
import { transaction } from '../db.js'
import { parseArgs, uuid, type CliCommand } from './args.js'
import { findOperation, recordCliAudit } from './operation-support.js'

/**
 * `operation-cancel <operation-id> --confirm <operation-id> --reason ...`: closes a stuck shared job as failed
 * (`requestSharedJobAbandon`; the worker closes it only when the effect is observed absent). Legacy operations have no cancel.
 */
export const operationCancel: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: ['operation-id'], options: ['confirm'] })
  const id = uuid(parsed.positional[0])
  if (parsed.options.confirm !== id) throw new Error('--confirm must repeat the operation id')
  const target = await findOperation(pool, id)
  if (!target) throw new Error('operation not found')
  if (target.kind === 'legacy') throw new Error('legacy operations cannot be cancelled')
  const closed = await pool.query("SELECT 1 FROM shared_job_abandonments WHERE job_id=$1 AND state='abandoned'", [id])
  if (target.state === 'failed' && closed.rowCount) { out(`already abandoned: shared job ${id}`); return }
  if (target.state !== 'needs_intervention') throw new Error(`shared job is ${target.state}; only a job in needs_intervention can be cancelled`)
  if (!isAbandonableOperation(target.operation)) throw new Error(new UnsupportedAbandonOperation(target.operation).detail)
  if (parsed.dryRun) {
    await transaction(pool, client => requireJobAuthority(client, target.tenantId, hostOperatorActor()))
    const pending = await pool.query("SELECT 1 FROM shared_job_abandonments WHERE job_id=$1 AND state='pending'", [id])
    out(pending.rowCount ? `dry run: abandon of shared job ${id} is already requested` : `dry run: would request abandon of shared job ${id}`)
    return
  }
  const result = await requestSharedJobAbandon(pool, target.tenantId, id, hostOperatorActor(), parsed.reason)
  if (result.replay) { out(`already abandoned: request for shared job ${id} is pending`); return }
  await recordCliAudit(pool, { operator: parsed.operator, action: 'operation.cancel_requested', subject: id, reason: parsed.reason })
  out(`cancel requested: shared job ${id} will be abandoned once its effect is observed absent`)
}
