import {
  platformOperationAbandonInputSchema, platformOperationActionSchema, platformOperationRecoverInputSchema, type PlatformOperationAbandonInput, type PlatformOperationRecoverInput,
} from '@liwan/commercial-contracts/platform'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { requestSharedJobAbandon } from '../shared/job-abandon.js'
import { requestSharedJobRecovery } from '../shared/job-recovery.js'
import { findOperation } from '../shared/operation-target.js'
import { platformJobActor } from './actors.js'
import { uuidPath } from './read/common.js'
import type { PlatformRoute, PlatformRouteContext } from './routes.js'

/** The refusals of the job functions, which throw plain errors named by their code, with the status the caller gets. */
const REFUSALS = new Map([['shared_job_not_recoverable', 409], ['shared_job_cleaned', 409], ['shared_job_not_abandonable', 409], ['shared_job_forbidden', 403], ['tenant_operations_unavailable', 409]])

type JobRequest = typeof requestSharedJobRecovery | typeof requestSharedJobAbandon

/** Records the request for the worker, which checks the acting user's grant again before it carries it out: 202 for a new one, 200 for one already waiting. */
async function requestOn({ pool, actor, match }: PlatformRouteContext<unknown>, reason: string, request: JobRequest, unsupported: string) {
  const id = match[1]!
  const target = await findOperation(pool, id)
  if (!target) throw new CommercialHttpError('not_found', 404)
  if (target.kind === 'legacy') throw new CommercialHttpError(unsupported, 409)
  try {
    const { job_id, state, replay } = await request(pool, target.tenantId, id, platformJobActor(actor), reason)
    return { status: replay ? 200 : 202, data: platformOperationActionSchema.parse({ operation_id: job_id, state, replay }) }
  } catch (error) {
    const status = error instanceof Error ? REFUSALS.get(error.message) : undefined
    throw status ? new CommercialHttpError((error as Error).message, status) : error
  }
}

/** 409 and not the vendor route's 503: the platform API hides the code of a 5xx answer. */
function requireSharedTenancy() {
  if (process.env.LIWAN_TENANCY_MODE !== 'shared') throw new CommercialHttpError('shared_execution_unavailable', 409)
}

const recover: PlatformRoute<PlatformOperationRecoverInput> = {
  name: 'operations.recover',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/operations/${uuidPath}/recover$`),
  capability: 'operations.manage',
  input: platformOperationRecoverInputSchema,
  target: match => match[1]!,
  async handler(context) {
    requireSharedTenancy()
    return requestOn(context, context.input.reason, requestSharedJobRecovery, 'shared_job_not_recoverable')
  },
}

const abandon: PlatformRoute<PlatformOperationAbandonInput> = {
  name: 'operations.abandon',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/operations/${uuidPath}/abandon$`),
  capability: 'operations.manage',
  input: platformOperationAbandonInputSchema,
  target: match => match[1]!,
  async handler(context) {
    requireSharedTenancy()
    if (context.input.confirm_operation_id !== context.match[1]) throw new CommercialHttpError('confirmation_mismatch', 422, 'confirm_operation_id')
    return requestOn(context, context.input.reason, requestSharedJobAbandon, 'shared_job_not_abandonable')
  },
}

export const OPERATION_ACTION_ROUTES: readonly PlatformRoute[] = [recover, abandon]
