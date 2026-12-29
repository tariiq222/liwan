import type { Pool } from 'pg'
import { claimOutbox, completeOutbox, deferOutbox, failOutbox, releaseOutbox, type OutboxRow } from '../commercial/outbox.js'
import { transaction } from '../db.js'
import { raiseDemoAlert } from './alerts.js'
import { CrmError, type CrmClient } from './crm-client.js'
import { submitIntake } from './intake.js'
import type { LeadDelivery } from './scheduler.js'
import { INTAKE_WINDOW_HOURS, type DemoSettings } from './settings.js'
import { DEMO_INTAKE_KIND, DEMO_QUOTE_KIND, DEMO_REFERENCE_KIND } from './transitions.js'

// Pending registrations and callbacks export contact details only. Old lifecycle jobs are settled locally, never sent.
// Jobs carry ids only, and historical quote text is cleared without ever being read.
const BATCH = 5

type CallbackJob = Pick<OutboxRow, 'id' | 'aggregate_id' | 'dedupe_key'>
type CallbackView = { sent_at: Date | null; delivered: boolean; email: string | null; phone: string | null; purged_at: Date | null }
const requestOf = (row: OutboxRow) => (row.payload as { request_id: string }).request_id

/** The worker refuses to start with demo delivery enabled but no dedicated callback intake key. */
export function createLeadDelivery({ pool, crm, settings }: { pool: Pool; crm: CrmClient; settings: DemoSettings }): LeadDelivery {
  const { crmKey, crmQuoteKey } = settings
  if (!crmQuoteKey) throw new Error('LIWAN_DEMO_CRM_QUOTE_KEY is required for demo callback delivery')
  const callbackKey = crmQuoteKey

  /** Only a registration has a separate window; a callback lasts as long as its registration contact fields. */
  async function postpone(row: OutboxRow, error: string): Promise<void> {
    if (row.kind !== DEMO_INTAKE_KIND) return deferOutbox(pool, row.id, error)
    const { closed, last } = (await pool.query<{ closed: boolean; last: boolean }>(
      `SELECT now() >= $1::timestamptz + make_interval(hours => $2) AS closed,
              now() + least(power(2, $3::int), 60) * interval '1 minute' >= $1::timestamptz + make_interval(hours => $2) AS last`,
      [row.created_at, INTAKE_WINDOW_HOURS, row.attempts])).rows[0]!
    if (last) await raiseDemoAlert(pool, 'lead_window_closed', row.kind)
    if (closed) await failOutbox(pool, row.id, 'window_closed')
    else await deferOutbox(pool, row.id, error)
  }

  /**
   * Lock the registration through the send and receipt: concurrent closing retries serialize here, as does contact purge. CRM's
   * intake deduplication matches email or phone if a process dies after the CRM accepts but before this transaction commits.
   */
  async function sendCallback(job: CallbackJob, signal: AbortSignal): Promise<void> {
    const windowClosed = await transaction(pool, async client => {
      await client.query('SELECT id FROM demo_requests WHERE id=$1 FOR UPDATE', [job.aggregate_id])
      const quote = (await client.query<CallbackView>(
        `SELECT q.sent_at,r.email,r.mobile AS phone,r.purged_at,
           EXISTS (SELECT 1 FROM demo_quotes sent WHERE sent.request_id=q.request_id AND sent.sent_at IS NOT NULL) AS delivered
         FROM demo_quotes q JOIN demo_requests r ON r.id=q.request_id
           JOIN commercial_outbox o ON o.id=$2 AND o.kind=$3 AND o.aggregate_id=q.request_id::text AND o.dedupe_key=q.id::text
         WHERE q.id=$1 AND q.request_id=$4 AND o.status='pending'`, [job.dedupe_key, job.id, DEMO_QUOTE_KIND, job.aggregate_id])).rows[0]
      if (!quote) {
        await failOutbox(client, job.id, 'request_missing')
        return false
      }
      if (quote.sent_at) {
        await client.query('UPDATE demo_quotes SET message=NULL WHERE id=$1', [job.dedupe_key])
        await completeOutbox(client, job.id)
        return false
      }
      // Several old quote rows may exist. A delivered callback of this demo is enough; this row was never delivered.
      if (quote.delivered) {
        await client.query('UPDATE demo_quotes SET message=NULL WHERE id=$1', [job.dedupe_key])
        await failOutbox(client, job.id, 'superseded')
        return false
      }
      if (quote.purged_at || !quote.email || !quote.phone) {
        await client.query('UPDATE demo_quotes SET message=NULL WHERE id=$1', [job.dedupe_key])
        await failOutbox(client, job.id, 'window_closed')
        return true
      }
      try {
        await crm.submitLead(callbackKey, { name: 'طلب اتصال من تجربة ليوان', email: quote.email, phone: quote.phone }, signal)
      } catch (error) {
        if (!(error instanceof CrmError) || error.code !== 'http_422') throw error
        await client.query('UPDATE demo_quotes SET message=NULL WHERE id=$1', [job.dedupe_key])
        await failOutbox(client, job.id, error.code)
        return false
      }
      await client.query('UPDATE demo_quotes SET sent_at=now(), message=NULL WHERE id=$1', [job.dedupe_key])
      await completeOutbox(client, job.id)
      return false
    })
    if (windowClosed) await raiseDemoAlert(pool, 'lead_window_closed', DEMO_QUOTE_KIND)
  }

  async function send(row: OutboxRow, signal: AbortSignal): Promise<void> {
    if (row.kind === DEMO_INTAKE_KIND) await submitIntake(pool, crm, crmKey, { requestId: requestOf(row), outboxId: row.id }, signal)
    else if (row.kind === DEMO_REFERENCE_KIND) await failOutbox(pool, row.id, 'delivery_disabled')
    else await sendCallback(row, signal)
  }

  /** False when the CRM did not answer usefully: an outage costs the worker one timeout. */
  async function attempt(row: OutboxRow, signal: AbortSignal): Promise<boolean> {
    try {
      await send(row, signal)
      return true
    } catch (error) {
      if (!(error instanceof CrmError)) throw error
      if (signal.aborted) {
        await releaseOutbox(pool, row.id)
        return false
      }
      if (error.code === 'http_404') await raiseDemoAlert(pool, 'crm_refused', error.code)
      await postpone(row, error.code)
      return error.code === 'http_422'
    }
  }

  return {
    async deliverDue(signal) {
      const rows = await claimOutbox(pool, [DEMO_INTAKE_KIND, DEMO_REFERENCE_KIND, DEMO_QUOTE_KIND], BATCH)
      let reachable = true
      for (const row of rows) {
        if (reachable && !signal.aborted) reachable = await attempt(row, signal)
        else await releaseOutbox(pool, row.id)
      }
    },
    async lastQuotes(requestId, signal) {
      const unsent = await pool.query<CallbackJob>(
        "SELECT id::text AS id, aggregate_id, dedupe_key FROM commercial_outbox WHERE kind=$1 AND aggregate_id=$2 AND status='pending' ORDER BY created_at,id", [DEMO_QUOTE_KIND, requestId])
      for (const row of unsent.rows) {
        if (signal.aborted) return
        try { await sendCallback(row, signal) }
        catch (error) {
          if (!(error instanceof CrmError)) throw error
          if (error.code === 'http_404') await raiseDemoAlert(pool, 'crm_refused', error.code)
          return
        }
      }
    },
  }
}
