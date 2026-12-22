import { createHash } from 'node:crypto'
import { enqueue } from '../http.js'
import { isRecoverableOperation, requestSharedJobRecovery, UnsupportedRecoveryOperation } from '../shared/job-recovery.js'
import { requireJobAuthority } from '../shared/job-store.js'
import { hostOperatorActor } from '../shared/registry-store.js'
import { transaction } from '../db.js'
import { parseArgs, uuid, type CliCommand } from './args.js'
import { findOperation, recordCliAudit } from './operation-support.js'

/** The legacy route's rule: only a failed read operation is retried. */
const RETRYABLE_TYPES = ['tenant.inspect', 'health']

/** A v4-shaped request id derived from the operation and the reason, so asking twice names one request and `enqueue` replays it. */
function retryRequestId(operationId: string, reason: string): string {
  const hex = createHash('sha256').update(`cli-retry:${operationId}:${reason}`).digest('hex')
  const variant = ((parseInt(hex[16]!, 16) & 0x3) | 0x8).toString(16)
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-4${hex.slice(13, 16)}-${variant}${hex.slice(17, 20)}-${hex.slice(20, 32)}`
}

/**
 * `operation-retry <operation-id> --reason ...`: queues a failed read operation again (legacy `operations`, the retry route's
 * rule and its `enqueue`) or asks for a stuck shared job to be reconciled by observation (`requestSharedJobRecovery`).
 */
export const operationRetry: CliCommand = async ({ pool, config, out }, args) => {
  const parsed = parseArgs(args, { positional: ['operation-id'] })
  const id = uuid(parsed.positional[0])
  const target = await findOperation(pool, id)
  if (!target) throw new Error('operation not found')
  const audit = () => recordCliAudit(pool, { operator: parsed.operator, action: 'operation.retry_requested', subject: id, reason: parsed.reason })
  if (target.kind === 'legacy') {
    if (target.status !== 'failed' || !RETRYABLE_TYPES.includes(target.type)) throw new Error('only a failed read operation can be retried')
    const requestId = retryRequestId(id, parsed.reason)
    if (parsed.dryRun) {
      const queued = await pool.query('SELECT 1 FROM operations WHERE request_id=$1', [requestId])
      out(queued.rowCount ? `dry run: retry of operation ${id} is already requested` : `dry run: would queue a ${target.type} retry of operation ${id}`)
      return
    }
    const result = await enqueue(pool, config, { actor: 0 }, target.tenantId, { type: target.type, request_id: requestId, reason: parsed.reason })
    if (result.status === 200) { out(`already requested: retry of operation ${id}`); return }
    await audit()
    out(`retry queued: operation ${(result.data as { id: string }).id} retries ${id}`)
    return
  }
  if (target.state !== 'needs_intervention') throw new Error(`shared job is ${target.state}; only a job in needs_intervention can be retried`)
  if (!isRecoverableOperation(target.operation)) throw new Error(new UnsupportedRecoveryOperation(target.operation).detail)
  if (parsed.dryRun) {
    await transaction(pool, client => requireJobAuthority(client, target.tenantId, hostOperatorActor()))
    const pending = await pool.query("SELECT 1 FROM shared_job_recoveries WHERE job_id=$1 AND state='pending'", [id])
    out(pending.rowCount ? `dry run: recovery of shared job ${id} is already requested` : `dry run: would request recovery of shared job ${id}`)
    return
  }
  const result = await requestSharedJobRecovery(pool, target.tenantId, id, hostOperatorActor(), parsed.reason)
  if (result.replay) { out(`already requested: recovery of shared job ${id}`); return }
  await audit()
  out(`retry queued: recovery of shared job ${id} requested`)
}
