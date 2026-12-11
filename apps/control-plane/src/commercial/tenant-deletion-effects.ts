import type { EffectPlan } from './tenant-deletion-plan.js'
import type { StorageDropResponse } from '../shared/tenant-storage.js'

/** The stages of `tools/shared_saas_lifecycle/tenant_drop_effect.py`. */
export type DropStage = 'verify' | 'stamp_marker' | 'drop_database' | 'remove_filestore' | 'remove_restore_copies' | 'purge_local_backups' | 'remove_side_files'
/** Called before every permit and on a heartbeat: throws when the runner no longer owns the request (lease or fence lost, withdrawn, authority gone). */
export type AssertOwned = () => Promise<void>

/**
 * What the runner may ask the outside world to do. The real implementation (`shared/tenant-deletion-effects-runner.ts`) runs the Python effects through the effect gate under the
 * permit and heartbeat protocol; tests inject a fake. Every method is idempotent by observation and returns names and counts only, never a secret.
 */
export interface DeletionEffects {
  stage(input: { stage: DropStage; plan: EffectPlan; planDigest: string; dryRun: boolean; assertOwned: AssertOwned }): Promise<Record<string, unknown>>
  /** Deletes every off-site object of the tenant and verifies the prefix is empty; throws `offsite_not_empty` otherwise. A dry run changes nothing, reaches no bucket and answers `would_purge` once the network gate accepts it. */
  purgeOffsite(input: { tenantId: string; settleSeconds: number; dryRun: boolean; assertOwned: AssertOwned }): Promise<Record<string, unknown>>
  /** Removes the tenant's bindings from the shared relay. `not_configured` when the control plane has no relay address and token. */
  unbindRelay(input: { tenantId: string; assertOwned: AssertOwned }): Promise<{ state: 'not_configured' | 'unbound' | 'absent' }>
  /** Purges the tenant's state from the configured telephony cell (`pbx-agent`: cell-db, sessions, queue, local recordings). `not_configured` when the network instance of the effect gate has no telephony agent URL and admin token (the control plane holds neither). */
  cleanTelephony(input: { tenantId: string; database: string; dryRun: boolean; assertOwned: AssertOwned }): Promise<{
    state: 'not_configured' | 'purged' | 'absent' | 'would_purge'
    cell_rows_deleted?: number
    queue_rows_deleted?: number
    sessions_deleted?: number
    recordings_deleted?: number
  }>
  /** Removes the control plane's own backup artifacts of this tenant: each item is a backup id and the path its row holds, which must resolve strictly under the backup root as `<id>` or `<id>.json`. */
  removeBackupArtifacts(items: { id: string; path: string }[]): Promise<{ removed: number }>
  /**
   * Empties and removes the tenant's own object storage: every object of its bucket, then the bucket, the keys and the IAM user. The shared policy and
   * group of the fixed policy mode serve other tenants and stay. A bucket too large for one run answers `emptying` and the next call continues.
   */
  removeStorage(input: { tenantId: string; database: string; requestId: string; assertOwned: AssertOwned }): Promise<StorageDropResponse>
}
