import type { Pool, PoolClient } from 'pg'
import { SERVICE_ASSERTION_SKEW_SECONDS } from '@liwan/commercial-contracts/server'

const NONCE_PRUNE_INTERVAL_MS = 60_000
export type SignedNonce = { issuer: string; nonce: string; timestamp: number }

export async function claimServiceNonce(db: Pool | PoolClient, { issuer, nonce, timestamp }: SignedNonce): Promise<boolean> {
  // Keep the record through the last whole second in which the signed request is valid. Never renew an existing nonce.
  const result = await db.query(`INSERT INTO service_nonces(issuer,nonce,expires_at)
    SELECT $1,$2,to_timestamp($3::bigint + $4::int + 1)
    WHERE abs(floor(extract(epoch FROM clock_timestamp())) - $3::bigint) <= $4::int
    ON CONFLICT DO NOTHING RETURNING nonce`, [issuer, nonce, timestamp, SERVICE_ASSERTION_SKEW_SECONDS])
  // A statement that waited on another transaction must also finish within the signature window.
  return result.rowCount === 1 && Math.abs(Math.floor(Date.now() / 1000) - timestamp) <= SERVICE_ASSERTION_SKEW_SECONDS
}

const PRUNE_SQL = `WITH permit AS MATERIALIZED (
  SELECT pg_try_advisory_xact_lock(hashtextextended('control-plane:prune-service-nonces', 0)) AS held
)
DELETE FROM service_nonces USING permit WHERE permit.held AND expires_at <= clock_timestamp()`

type Dispatch = (work: () => Promise<unknown>) => Promise<unknown> | undefined

/** Housekeeping is independent of nonce claims. Never overlap sweeps or log request material. */
export function startServiceNoncePruning(pool: Pool, dispatch: Dispatch = (work) => work()): () => void {
  let running = false
  const timer = setInterval(async () => {
    if (running) return
    running = true
    try { await dispatch(() => pool.query(PRUNE_SQL)) }
    catch { console.error('[control-plane] service nonce prune failed') }
    finally { running = false }
  }, NONCE_PRUNE_INTERVAL_MS).unref()
  return () => clearInterval(timer)
}
