import { CommercialHttpError } from '../commercial/lifecycle.js'
import { withdrawDeletion } from '../commercial/tenant-deletion.js'
import { latestTenantDeletionRequest } from '../commercial/tenant-deletion-read.js'
import { parseArgs, uuid, type CliCommand } from './args.js'

/**
 * `deletion-withdraw <customer-id> --reason ...`: the team's withdrawal of a customer's open deletion request, the vendor route's own
 * `withdrawDeletion`. It never asks, confirms or runs a deletion. Past the point of no return the answer is the route's `deletion_in_progress`.
 */
export const deletionWithdraw: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: ['customer-id'] })
  const customerId = uuid(parsed.positional[0])
  if (!(await pool.query('SELECT 1 FROM customers WHERE id=$1', [customerId])).rowCount) throw new Error('customer not found')
  const request = await latestTenantDeletionRequest(pool, customerId)
  if (!request) { out(`no deletion request: customer ${customerId}`); return }
  const where = `deletion request ${request.id} of customer ${customerId}`
  if (request.state === 'withdrawn') { out(`already withdrawn: ${where}`); return }
  if (request.state === 'deleted' || (request.state === 'deleting' && request.committed_at)) throw new CommercialHttpError('deletion_in_progress', 409)
  if (parsed.dryRun) { out(`dry run: would withdraw ${where} (now ${request.state})`); return }
  await withdrawDeletion(pool, { customer_id: customerId, by: 'vendor', actor: parsed.operator, client_address: null, reason: parsed.reason })
  // A withdrawal that landed between the read above and the call is the other writer's, not this command's.
  const after = (await pool.query('SELECT state,withdrawn_actor FROM tenant_deletion_requests WHERE id=$1', [request.id])).rows[0]
  if (after?.state !== 'withdrawn') throw new Error(`${where} is ${after?.state ?? 'gone'} after the withdrawal`)
  out(after.withdrawn_actor === parsed.operator ? `withdrew ${where} (was ${request.state})` : `already withdrawn: ${where}`)
}
