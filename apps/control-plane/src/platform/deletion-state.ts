import { platformDeletionStateInputSchema, platformDeletionStateSchema } from '@liwan/commercial-contracts/platform'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { tenantDeletionRunOf } from '../commercial/tenant-deletion-read.js'
import { recordAnswer, uuidPath } from './read/common.js'
import type { PlatformRoute } from './routes.js'

type DeletionRun = NonNullable<Awaited<ReturnType<typeof tenantDeletionRunOf>>>

/** Each field is named here, so nothing else the run carries (the plan and its digest, a step's intent and evidence, typed reasons) can pass. */
function deletionItem({ request, restore_hold_until, prechecks, steps }: DeletionRun) {
  return {
    id: request.id, state: request.state, requested_at: request.requested_at, confirmed_at: request.confirmed_at, due_at: request.due_at, due_marked_at: request.due_marked_at,
    hold_until: request.hold_until, deleting_at: request.deleting_at, committed_at: request.committed_at, deleted_at: request.deleted_at,
    withdrawn_at: request.withdrawn_at, withdrawn_by: request.withdrawn_by, stuck_at: request.stuck_at, stuck_code: request.stuck_code, restore_hold_until,
    prechecks: { blocked_by: prechecks.blocked_by, checks: prechecks.checks.map(({ code, ok }) => ({ code, ok })) },
    steps: steps.map(({ step, state, attempts, failures, started_at, finished_at, next_attempt_at, error_code }) => ({ step, state, attempts, failures, started_at, finished_at, next_attempt_at, error_code })),
  }
}

const deletionState: PlatformRoute<Record<string, never>> = {
  name: 'workspaces.deletion.state',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/deletion/state$`),
  capability: 'workspaces.read',
  input: platformDeletionStateInputSchema,
  target: match => match[1]!,
  async handler({ pool, match }) {
    const customerId = match[1]!
    if (!(await pool.query('SELECT 1 FROM customers WHERE id=$1', [customerId])).rowCount) throw new CommercialHttpError('not_found', 404)
    // Whether the runner is armed is not part of this answer, so no mode is looked up for it.
    const run = await tenantDeletionRunOf(pool, customerId, { enabled: false, reason: null })
    return recordAnswer(platformDeletionStateSchema, { deletion: run && deletionItem(run) })
  },
}

export const DELETION_STATE_ROUTES: readonly PlatformRoute[] = [deletionState]
