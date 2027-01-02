import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { newToken } from '../admin-auth/crypto.js'
import { transaction } from '../db.js'
import { logCode } from '../log-text.js'
import { enterTokenHash, sealCredentials, sealEnterToken, type DemoKeys, type EntryCredentials } from './crypto.js'
import { DemoEffectFailure, type DemoEffects } from './effect-runner.js'
import { publicationDue, publishRegistry, type LeasedTransaction } from './registry.js'
import { DROP_ALERT_FAILURES, LEASE_HEARTBEAT_MS, LEASE_SECONDS, MAX_CLONE_FAILURES, ROTATE_GIVE_UP_MINUTES } from './settings.js'
import { clearVisitorOf, endReference, endSession, failSession, setReference } from './transitions.js'

// One pass of the engine: publish what the rows say, run the one effect that is due, record it, publish again. The pass holds the lease of
// demo_registry_state, so two workers never touch one demo database, also when one of them died while its effect was still being stopped.

/** Implemented by lead-delivery.ts. Neither call throws for an unreachable CRM. */
export type LeadDelivery = { deliverDue(signal: AbortSignal): Promise<void>; lastQuotes(requestId: string, signal: AbortSignal): Promise<void> }
export type EngineLog = (message: string, error?: unknown) => void
export type PassDeps = {
  pool: Pool
  registryPath: string
  effects: DemoEffects
  /** Undefined while the demo is switched off: then nothing is cloned and no credentials are made. */
  keys: DemoKeys | undefined
  signal: AbortSignal
  /** A fresh matching CRM pair proof is required to start a new database; cleanup and reentry remain available. */
  allowClone?: boolean
  leadDelivery?: LeadDelivery
  raiseAlert?: (code: 'drop_failing', detail: string) => Promise<void>
}
type Lease = {
  transaction: LeasedTransaction
  /** Leaves the lease to lapse: an effect may still be running behind a stream that ended without an exit. */
  abandon(): void
}

/** Another worker took the lease: whatever this one still knows is out of date and must not be written. */
class LeaseLost extends Error {}

/** Runs `action` as the only demo worker. Does nothing when another one holds the lease. */
export async function withLease(pool: Pool, log: EngineLog, action: (lease: Lease) => Promise<void>): Promise<void> {
  const holder = randomUUID()
  const taken = await pool.query(
    `UPDATE demo_registry_state SET lease_holder=$1, lease_until=clock_timestamp() + make_interval(secs => $2)
     WHERE lease_until IS NULL OR lease_until < clock_timestamp()`, [holder, LEASE_SECONDS])
  if (!taken.rowCount) return
  let abandoned = false
  let beat: Promise<unknown> = Promise.resolve()
  const heartbeat = setInterval(() => {
    beat = pool.query('UPDATE demo_registry_state SET lease_until=clock_timestamp() + make_interval(secs => $2) WHERE lease_holder=$1', [holder, LEASE_SECONDS])
      .catch(error => log(`demo lease heartbeat failed: ${logCode(error)}`))
  }, LEASE_HEARTBEAT_MS)
  try {
    await action({
      transaction: work => transaction(pool, async client => {
        const held = await client.query('SELECT 1 FROM demo_registry_state WHERE lease_holder=$1 AND lease_until > clock_timestamp() FOR UPDATE', [holder])
        if (!held.rowCount) throw new LeaseLost()
        return work(client)
      }),
      abandon: () => { abandoned = true },
    })
  } catch (error) {
    if (!(error instanceof LeaseLost)) throw error
    log('demo lease was lost; the result of this pass is discarded')
  } finally {
    clearInterval(heartbeat)
    await beat
    if (!abandoned) await pool.query('UPDATE demo_registry_state SET lease_holder=NULL, lease_until=NULL WHERE lease_holder=$1', [holder])
  }
}

type DueEffect = {
  kind: 'extend' | 'clone' | 'rotate' | 'drop'
  id: string; slug: string; host: string; database_name: string; request_id: string
  state: 'provisioning' | 'active' | 'dropping' | 'failed'
  /** Lossless text of the row's own expiry: what is sent is what is recorded as applied. */
  expires_at: string
  email: string; name: string; company: string
}

/** The one effect to run now. Free slots bound the clones, so the drops behind them are never starved. */
async function nextEffect({ pool, keys, allowClone }: Pick<PassDeps, 'pool' | 'keys' | 'allowClone'>): Promise<DueEffect | undefined> {
  const { rows } = await pool.query<DueEffect>(
    `SELECT due.kind, s.id, s.slug, s.host, s.database_name, s.request_id, s.state, r.email, r.name, r.company,
            to_char(s.expires_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS expires_at
       FROM demo_sessions s JOIN demo_requests r ON r.id = s.request_id
       CROSS JOIN LATERAL (SELECT CASE
         WHEN s.state IN ('dropping', 'failed') THEN CASE WHEN NOT s.registry_published THEN 'drop' END
         WHEN s.expires_at <= now() THEN NULL
         WHEN s.state = 'active' AND (s.applied_expires_at <> s.expires_at OR s.database_verified_at IS NULL) THEN 'extend'
         WHEN NOT $1 THEN NULL
         WHEN s.state = 'provisioning' AND r.purged_at IS NULL AND $2 THEN 'clone'
         WHEN s.registry_published AND EXISTS (SELECT 1 FROM demo_handoffs h WHERE h.session_id = s.id AND h.state = 'pending') THEN 'rotate'
       END AS kind) due
      WHERE s.dropped_at IS NULL AND s.next_attempt_at <= now() AND due.kind IS NOT NULL
      ORDER BY array_position(ARRAY['extend', 'clone', 'rotate', 'drop'], due.kind), s.next_attempt_at, s.created_at LIMIT 1`, [keys !== undefined, allowClone === true])
  return rows[0]
}

export const passDue = async (deps: PassDeps): Promise<boolean> => await publicationDue(deps.pool) || await nextEffect(deps) !== undefined

/**
 * Publishing comes first in every pass, whatever made it due: it reads the file back, so a drop that follows it never removes a database whose
 * host is still open. A publication that fails throws, and nothing runs after it.
 */
export async function runPass(deps: PassDeps, lease: Lease): Promise<void> {
  await publishRegistry(deps.pool, deps.registryPath, lease.transaction)
  const due = deps.signal.aborted ? undefined : await nextEffect(deps)
  if (!due) return
  try { await runEffect(deps, lease, due) } catch (error) {
    if (!(error instanceof DemoEffectFailure)) throw error
    if (!error.ended) lease.abandon()
    await settleFailure(deps, lease, due, error.code)
  }
  if (!deps.signal.aborted && await publicationDue(deps.pool)) await publishRegistry(deps.pool, deps.registryPath, lease.transaction)
}

async function runEffect(deps: PassDeps, lease: Lease, due: DueEffect): Promise<void> {
  const { effects } = deps
  switch (due.kind) {
    case 'extend':
      await effects.extend(due.database_name, due.expires_at)
      return settle(lease, due, client => settleExtend(client, due))
    case 'clone': {
      const credentials = await cloneOrClear(effects, due)
      if (credentials) await settle(lease, due, client => settleClone(client, due, deps.keys!, credentials))
      return
    }
    case 'rotate': {
      const credentials = await effects.rotate(due.database_name)
      return settle(lease, due, client => settleRotate(client, due, deps.keys!, credentials))
    }
    case 'drop':
      if (due.state === 'dropping') await deps.leadDelivery?.lastQuotes(due.request_id, deps.signal)
      await effects.drop(due.database_name)
      return settle(lease, due, client => settleDrop(client, due))
  }
}

/** A database that is already there belongs to a clone whose credentials were lost: it is dropped, and the next pass clones again. */
async function cloneOrClear(effects: DemoEffects, due: DueEffect): Promise<EntryCredentials | undefined> {
  try {
    return await effects.clone({ database: due.database_name, host: due.host, expiresAt: due.expires_at, login: due.email, adminName: due.name, companyName: due.company })
  } catch (error) {
    if (!(error instanceof DemoEffectFailure) || error.code !== 'demo_database_exists') throw error
    await effects.drop(due.database_name)
    return undefined
  }
}

/** Records a result under the lease, and only on a session that is still in the state the effect was started for. */
async function settle(lease: Lease, due: DueEffect, record: (client: PoolClient) => Promise<void>): Promise<void> {
  await lease.transaction(async client => {
    const current = await client.query('SELECT 1 FROM demo_sessions WHERE id=$1 AND state=$2 AND dropped_at IS NULL FOR UPDATE', [due.id, due.state])
    if (current.rowCount) await record(client)
  })
}

const CLEAR_FAILURES = 'failures=0, last_error=NULL, next_attempt_at=now()'

async function settleExtend(client: PoolClient, due: DueEffect): Promise<void> {
  const moved = (await client.query<{ moved: boolean }>('SELECT applied_expires_at <> $2::timestamptz AS moved FROM demo_sessions WHERE id=$1', [due.id, due.expires_at])).rows[0]!.moved
  await client.query(`UPDATE demo_sessions SET applied_expires_at=$2, database_verified_at=now(), ${CLEAR_FAILURES} WHERE id=$1`, [due.id, due.expires_at])
  if (moved) await setReference(client, due.request_id, 'active')
}

async function settleClone(client: PoolClient, due: DueEffect, keys: DemoKeys, credentials: EntryCredentials): Promise<void> {
  await client.query(`UPDATE demo_sessions SET state='active', applied_expires_at=$2, database_verified_at=now(), ${CLEAR_FAILURES} WHERE id=$1`, [due.id, due.expires_at])
  await sealPendingHandoffs(client, due.id, keys, credentials)
}

/** The password of every earlier link died with the rotation, so those links go before the waiting ones get the new one. */
async function settleRotate(client: PoolClient, due: DueEffect, keys: DemoKeys, credentials: EntryCredentials): Promise<void> {
  await client.query(`UPDATE demo_sessions SET database_verified_at=now(), ${CLEAR_FAILURES} WHERE id=$1`, [due.id])
  await client.query("UPDATE demo_handoffs SET state='expired', credentials_box=NULL, enter_token_box=NULL WHERE session_id=$1 AND state IN ('sealed', 'ready')", [due.id])
  await sealPendingHandoffs(client, due.id, keys, credentials)
}

async function sealPendingHandoffs(client: PoolClient, sessionId: string, keys: DemoKeys, credentials: EntryCredentials): Promise<void> {
  const { rows } = await client.query<{ id: string }>("SELECT id FROM demo_handoffs WHERE session_id=$1 AND state='pending' FOR UPDATE", [sessionId])
  for (const { id } of rows) {
    const token = newToken()
    await client.query("UPDATE demo_handoffs SET state='sealed', token_hash=$2, credentials_box=$3, enter_token_box=$4 WHERE id=$1",
      [id, enterTokenHash(token), sealCredentials(keys, id, credentials), sealEnterToken(keys, id, token)])
  }
}

/** The cleanup drop of a failed demo changes nothing but its slot: its lead and its visitor were settled when it failed. */
async function settleDrop(client: PoolClient, due: DueEffect): Promise<void> {
  await client.query(`UPDATE demo_sessions SET state=CASE state WHEN 'dropping' THEN 'dropped' ELSE state END, dropped_at=now(), ${CLEAR_FAILURES} WHERE id=$1`, [due.id])
  if (due.state !== 'dropping') return
  await endReference(client, due.request_id)
  await clearVisitorOf(client, due.id)
}

/** Not the demo's fault: another lifecycle effect holds the runtime, or this worker is being stopped. */
const UNCOUNTED: ReadonlySet<string> = new Set(['runtime_busy', 'authority_lost'])

async function settleFailure(deps: PassDeps, lease: Lease, due: DueEffect, code: string): Promise<void> {
  let failures = 0
  await settle(lease, due, async client => {
    if (code === 'demo_database_missing' && due.state === 'active') {
      await endSession(client, due.id, { reason: 'database_missing', revokeClaim: true })
      return
    }
    failures = (await client.query<{ failures: number }>(
      UNCOUNTED.has(code)
        ? "UPDATE demo_sessions SET last_error=$2, next_attempt_at=now() + interval '15 seconds' WHERE id=$1 RETURNING failures"
        : `UPDATE demo_sessions SET last_error=$2, failures=failures + 1, next_attempt_at=now() + least(30 * power(2, least(failures, 5)), 900) * interval '1 second'
           WHERE id=$1 RETURNING failures`, [due.id, code])).rows[0]!.failures
    if (due.kind === 'clone' && failures >= MAX_CLONE_FAILURES) await failSession(client, { id: due.id, requestId: due.request_id }, 'clone_failed')
    if (due.kind === 'rotate') await giveUpOldReentries(client, due.id)
  })
  if (due.kind === 'drop' && failures >= DROP_ALERT_FAILURES) await deps.raiseAlert?.('drop_failing', due.slug)
}

const giveUpOldReentries = (client: PoolClient, sessionId: string) => client.query(
  "UPDATE demo_handoffs SET state='failed' WHERE session_id=$1 AND state='pending' AND created_at < now() - make_interval(mins => $2)", [sessionId, ROTATE_GIVE_UP_MINUTES])
