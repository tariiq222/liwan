import type { Pool } from 'pg'
import type { Config } from '../config.js'
import { failOutbox } from '../commercial/outbox.js'
import { transaction } from '../db.js'
import { logCode } from '../log-text.js'
import type { SharedRuntimeConfig } from '../shared/runtime-config.js'
import { demoKeys } from './crypto.js'
import { createDemoEffects, type DemoEffects } from './effect-runner.js'
import { demoRegistryPath, findMissingDatabases, registryIsStale } from './registry.js'
import {
  CLASSIFICATION_HINT_EVERY_MS, CLONE_TIMEOUT_MINUTES, DELIVERY_RETENTION_HOURS, INTAKE_WINDOW_HOURS, MAINTENANCE_EVERY_MS, SESSION_RETENTION_DAYS, type DemoSettings,
} from './settings.js'
import {
  clearVisitor, DEMO_INTAKE_KIND, DEMO_QUOTE_KIND, DEMO_REFERENCE_KIND, endSession, failSession, HELD_BY_UNFINISHED_DEMO, lockAllocation, setReference,
} from './transitions.js'
import { passDue, runPass, withLease, type EngineLog, type LeadDelivery, type PassDeps } from './worker.js'

export { DemoEffectFailure, type DemoEffects } from './effect-runner.js'
export type { LeadDelivery } from './worker.js'

export type DemoEngineDeps = {
  pool: Pool; config: Config; runtime: SharedRuntimeConfig; settings?: DemoSettings; signal: AbortSignal
  leadDelivery?: LeadDelivery; effects?: DemoEffects; raiseAlert?: PassDeps['raiseAlert']
  log: EngineLog
}

/**
 * The demo step of the shared worker's maintenance list: awaited, one effect per pass, so it never overlaps a tenant's effect. Without
 * settings (the demo is switched off) it still ends, unpublishes and drops the demos that exist, and starts nothing.
 */
export function createDemoEngine(deps: DemoEngineDeps): { tick(): Promise<void> } {
  const { pool, settings, signal, log, leadDelivery } = deps
  if (settings && !settings.crmQuoteKey) throw new Error('LIWAN_DEMO_CRM_QUOTE_KEY is required by the shared worker when LIWAN_DEMO_ENABLED is true')
  const registryPath = demoRegistryPath(deps.config, deps.runtime)
  const pass: PassDeps = {
    pool, registryPath, signal, leadDelivery, raiseAlert: deps.raiseAlert,
    effects: deps.effects ?? createDemoEffects({ config: deps.config, signal }),
    keys: settings && demoKeys(settings.secret),
  }
  const classificationAskedAt = new Map<string, number>()
  const mayAskAgain = (sessionId: string): boolean => {
    const asked = classificationAskedAt.get(sessionId)
    if (asked !== undefined && performance.now() - asked < CLASSIFICATION_HINT_EVERY_MS) return false
    classificationAskedAt.set(sessionId, performance.now())
    return true
  }
  let checkedAt = -Infinity
  let sweptAt = -Infinity
  let stale = false

  const steps: { name: string; run(): Promise<void> }[] = [
    { name: 'check', run: async () => {
      if (performance.now() - checkedAt < MAINTENANCE_EVERY_MS) return
      await findMissingDatabases(pool, deps.runtime.stateDir, mayAskAgain)
      stale = await registryIsStale(pool, registryPath)
      checkedAt = performance.now()
    } },
    { name: 'sweep', run: async () => {
      if (performance.now() - sweptAt < MAINTENANCE_EVERY_MS) return
      await sweep(pool, settings !== undefined)
      sweptAt = performance.now()
    } },
    { name: 'pass', run: async () => {
      // Nothing is published before this process has looked for missing databases once.
      if (checkedAt === -Infinity || !(stale || await passDue(pass))) return
      await withLease(pool, log, async lease => {
        await runPass(pass, lease)
        stale = false
      })
    } },
    { name: 'leads', run: async () => { await leadDelivery?.deliverDue(signal) } },
  ]

  return {
    async tick() {
      let failure: Error | undefined
      for (const step of steps) {
        if (signal.aborted) break
        // Only the step and a code leave the engine: a database or mail error can quote a visitor's data.
        try { await step.run() } catch (error) { failure ??= new Error(`demo step ${step.name} failed: ${logCode(error)}`) }
      }
      if (failure) throw failure
    },
  }
}

/** Ends what ran out and removes what is no longer needed. Every step is safe to repeat. */
async function sweep(pool: Pool, enabled: boolean): Promise<void> {
  await endExpiredSessions(pool)
  await failStuckClones(pool, enabled)
  await expireHandoffs(pool, enabled)
  await expireIntakes(pool)
  await clearOldVisitors(pool)
  await endUnconfirmedForms(pool)
  await settleObsoleteReferences(pool)
  await deleteOldRows(pool)
}

async function endExpiredSessions(pool: Pool): Promise<void> {
  const { rows } = await pool.query<{ id: string }>("SELECT id FROM demo_sessions WHERE state IN ('provisioning', 'active') AND expires_at <= now()")
  for (const { id } of rows) {
    await transaction(pool, async client => {
      // Read again under the lock: an operator may have extended it.
      const expired = await client.query('SELECT 1 FROM demo_sessions WHERE id=$1 AND expires_at <= now() FOR UPDATE', [id])
      if (expired.rowCount) await endSession(client, id, { reason: 'expired', revokeClaim: false })
    })
  }
}

async function failStuckClones(pool: Pool, enabled: boolean): Promise<void> {
  const { rows } = await pool.query<{ id: string; requestId: string; late: boolean }>(
    `SELECT id, request_id AS "requestId", created_at < now() - make_interval(mins => $1) AS late FROM demo_sessions WHERE state='provisioning'`, [CLONE_TIMEOUT_MINUTES])
  for (const session of rows) {
    if (session.late || !enabled) await transaction(pool, client => failSession(client, session, session.late ? 'clone_timeout' : 'clone_failed'))
  }
}

/** A link somebody is redeeming right now is skipped, not waited for: the next sweep sees what became of it. */
async function expireHandoffs(pool: Pool, enabled: boolean): Promise<void> {
  await pool.query(
    `UPDATE demo_handoffs SET state='expired', credentials_box=NULL, enter_token_box=NULL WHERE id IN (
       SELECT id FROM demo_handoffs WHERE (state='ready' AND expires_at <= now()) OR (state IN ('pending', 'sealed') AND status_expires_at <= now())
       FOR UPDATE SKIP LOCKED)`)
  if (!enabled) await pool.query("UPDATE demo_handoffs SET state='failed' WHERE state='pending'")
}

/** The CRM did not take the form within its day: the form is closed and the visitor's data goes. */
async function expireIntakes(pool: Pool): Promise<void> {
  const window = [INTAKE_WINDOW_HOURS]
  const { rows } = await pool.query<{ id: string }>("SELECT id FROM demo_requests WHERE intake_state='pending' AND created_at < now() - make_interval(hours => $1)", window)
  for (const { id } of rows) {
    await transaction(pool, async client => {
      const expired = await client.query("UPDATE demo_requests SET intake_state='expired' WHERE id=$1 AND intake_state='pending'", [id])
      if (!expired.rowCount) return
      await clearVisitor(client, [id])
      const queued = await client.query<{ id: string }>("SELECT id FROM commercial_outbox WHERE kind=$1 AND aggregate_id=$2 AND status='pending'", [DEMO_INTAKE_KIND, id])
      for (const row of queued.rows) await failOutbox(client, row.id, 'window_closed')
    })
  }
}

/** Holds the allocation lock, so a demo that is being made from a day-old form is either seen here or refused there. */
async function clearOldVisitors(pool: Pool): Promise<void> {
  await transaction(pool, async client => {
    await lockAllocation(client)
    const { rows } = await client.query<{ id: string }>(
      `SELECT r.id FROM demo_requests r WHERE r.purged_at IS NULL AND r.created_at < now() - make_interval(hours => $1) AND NOT ${HELD_BY_UNFINISHED_DEMO} ORDER BY r.id`,
      [INTAKE_WINDOW_HOURS])
    if (rows.length) await clearVisitor(client, rows.map(row => row.id))
  })
}

/**
 * Records locally that a form was never confirmed, once its fields are gone: from then on no code can confirm it. Nothing is said over what
 * another form of that lead reported later, nor over an unfinished demo of it; a confirmation that reported nothing does not count. A newer
 * form that can still be confirmed is waited for, also when the CRM received it first. A form in its last day before deletion is left alone,
 * because an older form that outweighed it may be deleted already.
 */
async function endUnconfirmedForms(pool: Pool): Promise<void> {
  await transaction(pool, async client => {
    await lockAllocation(client)
    const { rows } = await client.query<{ id: string }>(
      `SELECT r.id FROM demo_requests r WHERE r.reference_state='pending' AND r.verified_at IS NULL AND r.purged_at IS NOT NULL
          AND r.created_at > now() - make_interval(days => $1) + make_interval(hours => $2)
          AND NOT EXISTS (SELECT 1 FROM demo_requests o LEFT JOIN demo_sessions s ON s.request_id = o.id
                WHERE o.lead_id = r.lead_id AND o.id <> r.id
                  AND (o.reference_at > r.reference_at OR s.state IN ('provisioning', 'active', 'dropping')
                    OR (o.created_at > r.created_at AND o.reference_state IS NOT NULL AND o.purged_at IS NULL)))
        ORDER BY r.id`, [SESSION_RETENTION_DAYS, INTAKE_WINDOW_HOURS])
    for (const { id } of rows) await setReference(client, id, 'ended')
  })
}

/** Old external lifecycle jobs are retired without sending them or recording a successful delivery, also while demos are off. */
async function settleObsoleteReferences(pool: Pool): Promise<void> {
  await pool.query(
    `UPDATE commercial_outbox SET status='failed', processed_at=now(), payload=payload || jsonb_build_object('error', 'delivery_disabled')
       WHERE kind=$1 AND status='pending'`, [DEMO_REFERENCE_KIND])
}

async function deleteOldRows(pool: Pool): Promise<void> {
  await pool.query('DELETE FROM demo_codes WHERE expires_at <= now()')
  await pool.query('DELETE FROM demo_deliveries WHERE created_at < now() - make_interval(hours => $1)', [DELIVERY_RETENTION_HOURS])
  await pool.query(
    `DELETE FROM demo_sessions s WHERE s.dropped_at < now() - make_interval(days => $1) AND NOT EXISTS (
       SELECT 1 FROM demo_claims c WHERE c.session_id = s.id AND c.revoked_at IS NULL AND c.cooldown_until > now())`, [SESSION_RETENTION_DAYS])
  await pool.query(
    `DELETE FROM demo_requests r WHERE r.created_at < now() - make_interval(days => $1) AND r.purged_at IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM demo_sessions s WHERE s.request_id = r.id) AND NOT EXISTS (SELECT 1 FROM demo_handoffs h WHERE h.request_id = r.id)
       AND NOT EXISTS (SELECT 1 FROM commercial_outbox o WHERE o.kind = ANY($2) AND o.aggregate_id = r.id::text AND o.status = 'pending')`,
    [SESSION_RETENTION_DAYS, [DEMO_INTAKE_KIND, DEMO_REFERENCE_KIND, DEMO_QUOTE_KIND]])
}
