import {
  platformWorkspaceBackupStartInputSchema, platformWorkspaceBackupStartSchema, platformWorkspaceBackupStateInputSchema, platformWorkspaceBackupStateSchema, type PlatformWorkspaceBackupStartInput,
} from '@liwan/commercial-contracts/platform'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { requestWorkspaceBackup, workspaceBackupState } from '../shared/workspace-backup.js'
import { recordAnswer, uuidPath } from './read/common.js'
import type { PlatformRoute } from './routes.js'

/** Queues the backup for the worker, which checks the acting user's grant again before and while it runs: 202 for a new one, 200 for one the same request made before. */
const start: PlatformRoute<PlatformWorkspaceBackupStartInput> = {
  name: 'workspaces.backup.start',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/backup/start$`),
  capability: 'backups.start',
  input: platformWorkspaceBackupStartInputSchema,
  target: match => match[1]!,
  async handler({ pool, actor_user_id, match, input }) {
    const { id, state, replay } = await requestWorkspaceBackup(pool, { tenant_id: match[1]!, request_id: input.request_id, user_id: actor_user_id, reason: input.reason })
    return { status: replay ? 200 : 202, data: platformWorkspaceBackupStartSchema.parse({ operation_id: id, state, replay }) }
  },
}

const state: PlatformRoute<Record<string, never>> = {
  name: 'workspaces.backup.state',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/backup/state$`),
  capability: 'backups.read',
  input: platformWorkspaceBackupStateInputSchema,
  target: match => match[1]!,
  async handler({ pool, match }) {
    const found = await workspaceBackupState(pool, match[1]!)
    if (!found) throw new CommercialHttpError('not_found', 404)
    return recordAnswer(platformWorkspaceBackupStateSchema, found)
  },
}

export const WORKSPACE_BACKUP_ROUTES: readonly PlatformRoute[] = [start, state]
