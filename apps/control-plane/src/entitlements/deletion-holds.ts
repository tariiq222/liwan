import type { PoolClient } from 'pg'

/**
 * One reason a workspace deletion must wait. `sql` is a boolean expression that holds when nothing blocks; it may use
 * $1 (customer id), $2 (control tenant id), $3 (request id) and $4 (the time the request became due).
 * `immediateAlert`: a deferral by this hold needs the vendor at once instead of after 24 hours.
 */
export type DeletionHold = { code: string; sql: string; immediateAlert: boolean }
export type RenewalOutcome = { outcome: 'cancelled' | 'already_cancelled' | 'not_cancellable'; refusal: string | null }
export type DeletionWho = { actor: string; client_address: string | null }

/** What a commercial source contributes to deleting a tenant: its holds, what it freezes into the plan, and its step on confirmation. */
export interface DeletionHoldProvider {
  holds: readonly DeletionHold[]
  /** The source's records the deletion runner removes, frozen into the plan. */
  freeze(client: Pick<PoolClient, 'query'>, customerId: string): Promise<{ cardIds: string[] }>
  /** Runs in the confirming transaction: stops what the source would charge after the deletion. */
  onConfirmed(client: PoolClient, who: DeletionWho, customerId: string, requestId: string): Promise<RenewalOutcome>
}
