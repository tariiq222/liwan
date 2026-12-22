import type { PlatformBackupStatus, PlatformBackupWorkspace } from '@liwan/commercial-contracts/platform/read'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { workspaceTo } from '../operations/operationView'

export type BackupRow = Pick<PlatformBackupWorkspace, 'scheduled' | 'drill' | 'watch'> & {
  id: string
  label: string
  /** The workspace page, for a viewer who may open it; the control plane's own row has none. */
  to?: { path: string }
  /** Absent for the control plane's own row, which has no manual backups. */
  manual?: PlatformBackupWorkspace['manual']
}

/** The control plane's own evidence first, under `controlLabel`, then one row per workspace of the page. */
export function backupRows(status: PlatformBackupStatus, controlLabel: string, canOpen: boolean): BackupRow[] {
  const workspaces: BackupRow[] = status.items.map(item => ({
    id: item.workspace_id, label: item.workspace_name, to: canOpen ? workspaceTo(item.workspace_id) : undefined,
    scheduled: item.scheduled, drill: item.drill, watch: item.watch, manual: item.manual,
  }))
  return status.control ? [{ id: 'control-plane', label: controlLabel, ...status.control }, ...workspaces] : workspaces
}

export function scheduledTone({ state, outcome, daily, prune, rpo_breached }: PlatformBackupWorkspace['scheduled']): StatusTone {
  if (state !== 'reported' || outcome === 'unknown') return 'neutral'
  if (outcome === 'failed') return 'destructive'
  return outcome === 'held' || daily === 'owed' || daily === 'failed' || prune === 'failed' || rpo_breached ? 'warning' : 'info'
}

export const WATCH_TONES: Record<NonNullable<PlatformBackupWorkspace['watch']>['status'], StatusTone> = { fresh: 'info', stale: 'warning', unknown: 'neutral', uncovered: 'neutral' }

/** Whole minutes from the captured snapshot to the reading of the status, or null when nothing was captured. */
export const snapshotAgeMinutes = (capturedAt: string | null, checkedAt: string) =>
  capturedAt ? Math.round((Date.parse(checkedAt) - Date.parse(capturedAt)) / 60_000) : null
