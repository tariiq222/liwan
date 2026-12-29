import { platformActorLabel } from './actors.js'
import type { Pool } from 'pg'
import {
  platformSuspensionChangeInputSchema, platformSuspensionChangeSchema, platformSuspensionInputSchema, platformSuspensionSchema, type PlatformSuspension, type PlatformSuspensionChangeInput,
} from '@liwan/commercial-contracts/platform'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { moveVendorSuspension, SuspensionRefused } from '../entitlements/vendor-suspension.js'
import { recordAnswer, uuidPath } from './read/common.js'
import type { PlatformRoute, PlatformRouteContext } from './routes.js'

/** The suspension as `entitlement_state` holds it, whatever source feeds the workspace: billing writes its status there too. */
async function suspensionOf(pool: Pool, workspaceId: string): Promise<PlatformSuspension> {
  const row = (await pool.query("SELECT t.id AS workspace_id,COALESCE(e.source,'billing') AS source,e.status,e.suspension_reason FROM tenants t LEFT JOIN entitlement_state e ON e.control_tenant_id=t.id WHERE t.id=$1", [workspaceId])).rows[0]
  if (!row) throw new CommercialHttpError('not_found', 404)
  return row
}

async function change({ pool, actor, match, input }: PlatformRouteContext<PlatformSuspensionChangeInput>, move: 'suspend' | 'resume') {
  const workspaceId = match[1]!
  try {
    const { result } = await moveVendorSuspension(pool, { tenant_id: workspaceId, move, reason: input.reason, actor: platformActorLabel(actor) })
    const suspension = await suspensionOf(pool, workspaceId)
    // Nothing the vendor may lift, and still stopped: a suspension its source holds, or an ended workspace.
    if (move === 'resume' && result === 'unchanged' && (suspension.status === 'suspended' || suspension.status === 'ended')) throw new CommercialHttpError('workspace_not_suspended', 409)
    return recordAnswer(platformSuspensionChangeSchema, { ...suspension, changed: result === 'changed' })
  } catch (error) {
    throw error instanceof SuspensionRefused ? new CommercialHttpError(error.code, error.code === 'not_found' ? 404 : 409) : error
  }
}

const suspend: PlatformRoute<PlatformSuspensionChangeInput> = {
  name: 'workspaces.suspend',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/suspend$`),
  capability: 'workspaces.suspend',
  input: platformSuspensionChangeInputSchema,
  target: match => match[1]!,
  handler: context => change(context, 'suspend'),
}

const resume: PlatformRoute<PlatformSuspensionChangeInput> = {
  name: 'workspaces.resume',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/resume$`),
  capability: 'workspaces.suspend',
  input: platformSuspensionChangeInputSchema,
  target: match => match[1]!,
  handler: context => change(context, 'resume'),
}

const suspension: PlatformRoute<Record<string, never>> = {
  name: 'workspaces.suspension',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/suspension$`),
  capability: 'workspaces.read',
  input: platformSuspensionInputSchema,
  target: match => match[1]!,
  handler: async ({ pool, match }) => recordAnswer(platformSuspensionSchema, await suspensionOf(pool, match[1]!)),
}

export const WORKSPACE_SUSPENSION_ROUTES: readonly PlatformRoute[] = [suspend, resume, suspension]
