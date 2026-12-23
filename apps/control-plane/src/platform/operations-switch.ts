import type { Pool } from 'pg'
import {
  platformOperationsSwitchChangeSchema, platformOperationsSwitchInputSchema, platformOperationsSwitchSchema, platformOperationsSwitchSetInputSchema, type PlatformOperationsSwitchSetInput,
} from '@liwan/commercial-contracts/platform'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { onSharedRuntime } from '../entitlements/vendor-suspension.js'
import { setOperationsSwitch } from '../shared/operations-switch.js'
import { recordAnswer, uuidPath } from './read/common.js'
import type { PlatformRoute } from './routes.js'

async function workspaceOf(pool: Pool, workspaceId: string): Promise<{ hosting_model: string; operations_enabled: boolean }> {
  const row = (await pool.query('SELECT hosting_model,operations_enabled FROM tenants WHERE id=$1', [workspaceId])).rows[0]
  if (!row) throw new CommercialHttpError('not_found', 404)
  return row
}

const operationsSwitch: PlatformRoute<Record<string, never>> = {
  name: 'workspaces.operations_switch',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/operations-switch$`),
  capability: 'operations.manage',
  input: platformOperationsSwitchInputSchema,
  target: match => match[1]!,
  handler: async ({ pool, match }) => recordAnswer(platformOperationsSwitchSchema, { workspace_id: match[1]!, enabled: (await workspaceOf(pool, match[1]!)).operations_enabled }),
}

const setSwitch: PlatformRoute<PlatformOperationsSwitchSetInput> = {
  name: 'workspaces.operations_switch.set',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/operations-switch/set$`),
  capability: 'operations.manage',
  input: platformOperationsSwitchSetInputSchema,
  target: match => match[1]!,
  async handler({ pool, actor_user_id, match, input }) {
    const workspaceId = match[1]!
    if (!onSharedRuntime((await workspaceOf(pool, workspaceId)).hosting_model)) throw new CommercialHttpError('tenant_hosted_elsewhere', 409)
    const { changed } = await setOperationsSwitch(pool, { tenant_id: workspaceId, enabled: input.enabled, reason: input.reason, actor: `platform:${actor_user_id}` })
    return recordAnswer(platformOperationsSwitchChangeSchema, { workspace_id: workspaceId, enabled: input.enabled, changed })
  },
}

export const OPERATIONS_SWITCH_ROUTES: readonly PlatformRoute[] = [operationsSwitch, setSwitch]
