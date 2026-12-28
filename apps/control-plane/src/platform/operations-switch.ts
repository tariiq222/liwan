import { platformActorLabel } from './actors.js'
import type { Pool } from 'pg'
import {
  platformOperationsSwitchChangeSchema, platformOperationsSwitchInputSchema, platformOperationsSwitchSchema, platformOperationsSwitchSetInputSchema, type PlatformOperationsSwitchSetInput,
} from '@liwan/commercial-contracts/platform'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { setOperationsSwitch } from '../shared/operations-switch.js'
import { recordAnswer, uuidPath } from './read/common.js'
import type { PlatformRoute } from './routes.js'

async function operationsEnabled(pool: Pool, workspaceId: string): Promise<boolean> {
  const row = (await pool.query('SELECT operations_enabled FROM tenants WHERE id=$1', [workspaceId])).rows[0]
  if (!row) throw new CommercialHttpError('not_found', 404)
  return row.operations_enabled
}

const operationsSwitch: PlatformRoute<Record<string, never>> = {
  name: 'workspaces.operations_switch',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/operations-switch$`),
  capability: 'operations.manage',
  input: platformOperationsSwitchInputSchema,
  target: match => match[1]!,
  handler: async ({ pool, match }) => recordAnswer(platformOperationsSwitchSchema, { workspace_id: match[1]!, enabled: await operationsEnabled(pool, match[1]!) }),
}

const setSwitch: PlatformRoute<PlatformOperationsSwitchSetInput> = {
  name: 'workspaces.operations_switch.set',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/operations-switch/set$`),
  capability: 'operations.manage',
  input: platformOperationsSwitchSetInputSchema,
  target: match => match[1]!,
  async handler({ pool, actor, match, input }) {
    const workspaceId = match[1]!
    const { changed } = await setOperationsSwitch(pool, { tenant_id: workspaceId, enabled: input.enabled, reason: input.reason, actor: platformActorLabel(actor) })
    return recordAnswer(platformOperationsSwitchChangeSchema, { workspace_id: workspaceId, enabled: input.enabled, changed })
  },
}

export const OPERATIONS_SWITCH_ROUTES: readonly PlatformRoute[] = [operationsSwitch, setSwitch]
