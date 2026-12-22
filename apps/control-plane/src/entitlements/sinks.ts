import type { Pool, PoolClient } from 'pg'
import type { EffectReceipt } from '@liwan/commercial-contracts'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'

/**
 * What the delivery engine tells the source of a release while it delivers it. The engine never writes a source's own
 * records; each source keeps its bookkeeping behind these calls. Chosen by the release's `source` (providers.ts).
 */
export interface ReleaseSink {
  /** The delivery is about to write to the tenant (caller's transaction). */
  started(client: PoolClient, releaseId: string): Promise<void>
  /** The tenant confirmed the release with this receipt; runs its own transaction. */
  applied(pool: Pool, input: { releaseId: string; receipt: EffectReceipt; verifiedDigest: string }): Promise<void>
  /** The delivery ended without applying the release (caller's transaction). */
  failed(client: PoolClient, input: { releaseId: string; code: string }): Promise<void>
  /** The system stopped retrying the release's delivery (caller's transaction). */
  retryAbandoned(client: PoolClient, releaseId: string): Promise<void>
  /** The system queued the release's delivery again (caller's transaction). */
  retryQueued(client: PoolClient, releaseId: string): Promise<void>
  /**
   * Takes the source's own locks on the records `verifyTarget` reads (caller's transaction). The engine calls it before it
   * locks the seam's rows: a source's writers lock their own records first and the seam's rows after, so the engine must
   * take them in that order or it can deadlock with a writer.
   */
  lock(client: PoolClient, job: SharedReconfigureJob): Promise<void>
  /**
   * Proves the job's target with the source's own record of its pending change: throws `order_not_released` or
   * `stale_target` (caller's transaction, after `lock` and after the release passed the seam's checks).
   */
  verifyTarget(client: PoolClient, job: SharedReconfigureJob): Promise<void>
  /** Proves the recoverable predecessors a job carries (only a source that issues them implements it). */
  verifyPredecessors?(client: PoolClient, job: SharedReconfigureJob): Promise<void>
  /** Queues again the deliveries whose claim expired before anything was recorded for them (dispatcher tick). */
  requeueUnstarted?(pool: Pool): Promise<void>
}
