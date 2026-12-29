import type { Pool } from 'pg'
import { z } from 'zod'
import type { Config } from '../config.js'
import type { SharedFencedAdapter } from '../shared/job-worker.js'
import { withFoundingExecutionDisabledRoute } from '../shared/registry-store.js'
import { foundingExecutionBindingSchema, foundingExecutionGrantSchema, sameExecutionBinding, sameExecutionGrant } from './founding-execution-wire.js'
import { claimFoundingExecutionClosure, closeFoundingExecution, markFoundingExecutionClosing, pendingFoundingExecutionClosures, reconcileFoundingConfirmationHeld, recoverFoundingExecutionForClosure } from './founding-execution.js'

const stoppedReceipt = z.strictObject({ closed: z.literal(true), receipt_id: z.uuid().refine(value => value === value.toLowerCase()),
  foundingExecution: z.strictObject({ binding: foundingExecutionBindingSchema, grant: foundingExecutionGrantSchema }) })

/** Durable attempts recover to closure or audited source-confirmed denial, never renewed admission. One failed tenant does not stop the batch. */
export async function processFoundingClosures(pool: Pool, config: Config, adapter: SharedFencedAdapter,
  options: { log?: (message: string, error?: unknown) => void } = {}): Promise<void> {
  const sourceCall = adapter.foundingExecution, closeHost = adapter.closeFounding, path = config.tenantRegistryPath
  // Switching off new founding must not switch off this maintenance path. Missing authority retains the hold.
  if (!sourceCall || !closeHost || !path) return
  const source = { foundingExecution: sourceCall }
  for (const attempt of await pendingFoundingExecutionClosures(pool)) {
    try {
      if (!await claimFoundingExecutionClosure(pool, attempt)) continue
      await markFoundingExecutionClosing(pool, { binding: attempt.binding })
      // Disable even when the issue response/grant was lost; no source or host acknowledgment can stand in for file readback.
      const reconciled = await withFoundingExecutionDisabledRoute(pool, path, { binding: attempt.binding },
        () => attempt.grant ? reconcileFoundingConfirmationHeld(pool, source, { binding: attempt.binding, grant: attempt.grant }) : Promise.resolve(false))
      if (reconciled) continue
      const proof = await recoverFoundingExecutionForClosure(pool, source, attempt.binding.job_id)
      if (!sameExecutionBinding(proof.binding, attempt.binding) || (attempt.grant && !sameExecutionGrant(proof.grant, attempt.grant))) throw Error('founding_execution_identity')
      const stopped = stoppedReceipt.parse(await closeHost(proof))
      if (!sameExecutionBinding(stopped.foundingExecution.binding, proof.binding) || !sameExecutionGrant(stopped.foundingExecution.grant, proof.grant)) throw Error('founding_execution_closure_unconfirmed')
      // Recheck the exact disabled route after host closure, holding publication locks through the source acknowledgment, with no row transaction.
      await withFoundingExecutionDisabledRoute(pool, path, proof, () => closeFoundingExecution(pool, source, proof,
        { host_closed: true, route_disabled: true, receipt_id: stopped.receipt_id }))
    } catch (error) { options.log?.('founding closure remains held', error) }
  }
}
