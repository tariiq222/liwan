import { createHash, randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import type { CrmClient } from './crm-client.js'
import type { DemoSettings } from './settings.js'

export const CRM_READINESS_SECONDS = 60
export const CRM_PROBE_EVERY_MS = 15_000

type Binding = Pick<DemoSettings, 'crmUrl' | 'crmKey'>
type Database = Pick<Pool, 'query'>

/** Non-secret binding; changing the API's URL or registration key refuses the previous worker proof. */
export const demoCrmBinding = (settings: Binding): Buffer => createHash('sha256').update(JSON.stringify([settings.crmUrl, settings.crmKey])).digest()

/** Absent, expired and differently configured workers all fail closed, using the database clock. */
export async function demoCrmReady(pool: Database, settings: Binding, workerId?: string): Promise<boolean> {
  return (await pool.query(`SELECT 1 FROM demo_crm_readiness WHERE singleton AND binding_hash=$1
    AND ($2::uuid IS NULL OR worker_id=$2) AND verified_relation=tableoid AND verified_at >= pg_postmaster_start_time() AND verified_at <= clock_timestamp() AND expires_at > clock_timestamp()`, [demoCrmBinding(settings), workerId ?? null])).rowCount === 1
}

/** One shared worker generation. Probe failures refuse only demos; database failures propagate to its isolated demo step. */
export function createDemoCrmReadiness({ pool, crm, settings }: { pool: Database; crm?: Pick<CrmClient, 'readiness'>; settings?: DemoSettings }) {
  const workerId = randomUUID()
  let initialized = false
  let nextProbe = -Infinity
  let checking: Promise<boolean> | undefined
  async function clear(): Promise<void> {
    await pool.query(`INSERT INTO demo_crm_readiness(singleton,worker_id) VALUES(true,$1)
      ON CONFLICT(singleton) DO UPDATE SET worker_id=excluded.worker_id,binding_hash=NULL,verified_relation=NULL,verified_at=NULL,expires_at=NULL`, [workerId])
    initialized = true
    nextProbe = -Infinity
  }
  async function probe(signal: AbortSignal): Promise<boolean> {
    if (!initialized) await clear()
    nextProbe = performance.now() + CRM_PROBE_EVERY_MS
    let valid = false
    if (settings?.crmQuoteKey && settings.crmQuoteKey !== settings.crmKey && crm && !signal.aborted) {
      try {
        const registration = await crm.readiness(settings.crmKey, signal)
        const quote = await crm.readiness(settings.crmQuoteKey, signal)
        valid = !signal.aborted && registration.submission_purpose === 'registration' && quote.submission_purpose === 'quote'
          && registration.company_id === quote.company_id && registration.intake_id !== quote.intake_id
      } catch { valid = false } // A remote error may contain a key; neither it nor its response leaves this probe.
    }
    if (!valid) {
      await pool.query('UPDATE demo_crm_readiness SET binding_hash=NULL,verified_relation=NULL,verified_at=NULL,expires_at=NULL WHERE singleton AND worker_id=$1', [workerId])
      return false
    }
    // Renew atomically: a healthy periodic probe never closes admissions while it is in flight.
    return (await pool.query(`UPDATE demo_crm_readiness SET binding_hash=$2,verified_relation=tableoid,verified_at=statement_timestamp(),
      expires_at=statement_timestamp() + make_interval(secs => $3) WHERE singleton AND worker_id=$1`,
    [workerId, demoCrmBinding(settings!), CRM_READINESS_SECONDS])).rowCount === 1
  }
  return {
    clear,
    async verify(signal: AbortSignal): Promise<boolean> {
      if (checking) return checking
      if (initialized && performance.now() < nextProbe) return !!settings && !signal.aborted && demoCrmReady(pool, settings, workerId)
      checking = probe(signal)
      try { return await checking } finally { checking = undefined }
    },
  }
}
export type DemoCrmReadiness = ReturnType<typeof createDemoCrmReadiness>
