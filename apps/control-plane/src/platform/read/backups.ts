import { z } from 'zod'
import {
  PLATFORM_READ_PAGE_SIZE, platformBackupStatusSchema, platformPageInputSchema, platformWorkspaceBackupsInputSchema, platformWorkspaceBackupsSchema,
  type PlatformPageInput, type PlatformWorkspaceBackupsInput,
} from '@liwan/commercial-contracts/platform/read'
import { CommercialHttpError } from '../../commercial/lifecycle.js'
import { listSharedBackups } from '../../shared/backup-list.js'
import { listBackupStatus } from '../../shared/backup-status.js'
import type { PlatformRoute } from '../routes.js'
import { recordAnswer, uuidPath } from './common.js'
import { readSourcesFromEnv, type ReadSources } from './sources.js'

type Evidence = NonNullable<Awaited<ReturnType<typeof listBackupStatus>>['control']>

// Each part of the console's evidence is copied field by field, so a field the reader gains later is not returned until it is named here.
function evidenceOf({ scheduled, drill, watch }: Evidence) {
  return {
    scheduled: {
      state: scheduled.state, reported_at: scheduled.reported_at, captured_at: scheduled.captured_at, outcome: scheduled.outcome,
      daily: scheduled.daily, prune: scheduled.prune, storage: scheduled.storage, rpo_breached: scheduled.rpo_breached,
    },
    drill: drill && { finished_at: drill.finished_at, captured_at: drill.captured_at, verified: drill.verified, elapsed_seconds: drill.elapsed_seconds },
    watch: watch && { checked_at: watch.checked_at, status: watch.status },
  }
}

function backupsList(sources: () => ReadSources): PlatformRoute<PlatformPageInput> {
  return {
    name: 'backups.list',
    method: 'POST',
    pattern: /^\/v1\/platform\/backups$/,
    capability: 'backups.read',
    input: platformPageInputSchema,
    target: () => null,
    async handler({ pool, input }) {
      const { backupReportDir, tenantRegistryPath } = sources()
      const status = await listBackupStatus(pool, { page: input.page, directory: backupReportDir, registryPath: tenantRegistryPath, includeControl: true })
      return recordAnswer(platformBackupStatusSchema, {
        items: status.items.map(item => ({
          workspace_id: item.tenant_id, workspace_name: item.tenant_name, customer_id: item.customer_id, ...evidenceOf(item),
          manual: item.manual && { backup_id: item.manual.backup_id, created_at: item.manual.created_at },
        })),
        total: status.total, page: input.page, page_size: PLATFORM_READ_PAGE_SIZE, checked_at: status.checked_at, control: status.control && evidenceOf(status.control),
      })
    },
  }
}

/** The console's rule: the shared backup list exists only where the control plane runs shared executions. */
const sharedExecutionAvailable = () => process.env.LIWAN_TENANCY_MODE === 'shared'

const backupsWorkspace: PlatformRoute<PlatformWorkspaceBackupsInput> = {
  name: 'backups.workspace',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/backups$`),
  capability: 'backups.read',
  input: platformWorkspaceBackupsInputSchema,
  target: match => match[1]!,
  async handler({ pool, match }) {
    if (!sharedExecutionAvailable()) throw new CommercialHttpError('shared_execution_unavailable', 503)
    const workspaceId = match[1]!
    // The path pattern accepts any hex id; the reader refuses ids that are not RFC uuids.
    const listing = z.uuid().safeParse(workspaceId).success ? await listSharedBackups(pool, workspaceId) : null
    if (!listing) throw new CommercialHttpError('not_found', 404)
    return recordAnswer(platformWorkspaceBackupsSchema, {
      start: { allowed: listing.start.allowed, reason: listing.start.reason, job_id: listing.start.job_id },
      total: listing.total,
      items: listing.items.map(item => ({
        backup_id: item.backup_id, job_id: item.job_id, created_at: item.created_at, started_by: item.started_by,
        approval: item.approval && { approval_id: item.approval.approval_id, expires_at: item.approval.expires_at, approved_by: item.approval.approved_by },
        restores: item.restores.map(restore => ({ job_id: restore.job_id, approval_id: restore.approval_id, state: restore.state, created_at: restore.created_at })),
      })),
    })
  },
}

/** The backup routes read the operator paths from `sources`, which tests replace; the mounted routes read the environment. */
export const createBackupRoutes = (sources: () => ReadSources): readonly PlatformRoute[] => [backupsList(sources), backupsWorkspace]

export const BACKUP_ROUTES: readonly PlatformRoute[] = createBackupRoutes(() => readSourcesFromEnv())
