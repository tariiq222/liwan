import type { Pool } from 'pg'
import { demoQuoteSchema } from '@liwan/commercial-contracts'
import { claimOutbox, completeOutbox, deferOutbox, failOutbox, releaseOutbox, type OutboxRow } from '../commercial/outbox.js'
import { transaction } from '../db.js'
import { raiseDemoAlert } from './alerts.js'
import { CrmError, type CrmClient } from './crm-client.js'
import { createDemoCrmReadiness, type DemoCrmReadiness } from './crm-readiness.js'
import { submitIntake } from './intake.js'
import type { LeadDelivery } from './scheduler.js'
import { INTAKE_WINDOW_HOURS, type DemoSettings } from './settings.js'
import { clearQuoteDetails, DEMO_INTAKE_KIND, DEMO_QUOTE_KIND, DEMO_REFERENCE_KIND } from './transitions.js'

// New registrations export the four submitted fields; explicit sales requests add structured details. Old jobs are settled by migration.
// Jobs carry ids only. Sales details are cleared on delivery, permanent refusal or visitor purge.
const BATCH = 5

type CallbackJob = Pick<OutboxRow, 'id' | 'aggregate_id' | 'dedupe_key'>
type CallbackView = { sent_at: Date | null; delivered: boolean; name: string | null; registration_company: string | null; email: string | null; phone: string | null; purged_at: Date | null;
  company: string | null; activity: string | null; contact: 'registered' | 'alternate' | null; contact_name: string | null; contact_mobile: string | null }
const requestOf = (row: OutboxRow) => (row.payload as { request_id: string }).request_id

/** Pair verification gates sends while leaving queued work untouched for retry and normal expiry. */
export function createLeadDelivery({ pool, crm, settings, readiness = createDemoCrmReadiness({ pool, crm, settings }) }: { pool: Pool; crm: CrmClient; settings: DemoSettings; readiness?: DemoCrmReadiness }): LeadDelivery {
  const { crmKey, crmQuoteKey } = settings
  const callbackKey = crmQuoteKey!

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
        `SELECT q.sent_at,r.name,r.company AS registration_company,r.email,r.mobile AS phone,r.purged_at,
           q.company,q.activity,q.contact,q.contact_name,q.contact_mobile,
           EXISTS (SELECT 1 FROM demo_quotes sent WHERE sent.request_id=q.request_id AND sent.structured AND sent.sent_at IS NOT NULL) AS delivered
         FROM demo_quotes q JOIN demo_requests r ON r.id=q.request_id
           JOIN commercial_outbox o ON o.id=$2 AND o.kind=$3 AND o.aggregate_id=q.request_id::text AND o.dedupe_key=q.id::text
         WHERE q.id=$1 AND q.request_id=$4 AND q.structured AND o.status='pending'`, [job.dedupe_key, job.id, DEMO_QUOTE_KIND, job.aggregate_id])).rows[0]
      if (!quote) {
        await failOutbox(client, job.id, 'request_missing')
        return false
      }
      if (quote.sent_at) {
        await clearQuoteDetails(client, [job.aggregate_id])
        await completeOutbox(client, job.id)
        return false
      }
      // Historical receipts may remain after upgrade; only the explicit structured request may be delivered.
      if (quote.delivered) {
        await clearQuoteDetails(client, [job.aggregate_id])
        await failOutbox(client, job.id, 'superseded')
        return false
      }
      if (quote.purged_at || !quote.name || !quote.registration_company || !quote.email || !quote.phone) {
        await clearQuoteDetails(client, [job.aggregate_id])
        await failOutbox(client, job.id, 'window_closed')
        return true
      }
      const details = demoQuoteSchema.safeParse({ company: quote.company, activity: quote.activity, contact: quote.contact,
        ...(quote.contact === 'alternate' ? { contact_name: quote.contact_name, contact_mobile: quote.contact_mobile } : {}) })
      if (!details.success) {
        await clearQuoteDetails(client, [job.aggregate_id])
        await failOutbox(client, job.id, 'delivery_disabled')
        return false
      }
      try {
        await crm.submitLead(callbackKey, { name: quote.name, company: quote.registration_company, email: quote.email, phone: quote.phone,
          sales_request: { id: job.dedupe_key, ...details.data } }, signal)
      } catch (error) {
        if (!(error instanceof CrmError) || !['http_422', 'invalid_form'].includes(error.code)) throw error
        await clearQuoteDetails(client, [job.aggregate_id])
        await failOutbox(client, job.id, error.code)
        await raiseDemoAlert(client, 'sales_request_refused', error.code)
        return false
      }
      await client.query('UPDATE demo_quotes SET sent_at=now() WHERE id=$1', [job.dedupe_key])
      await clearQuoteDetails(client, [job.aggregate_id])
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
      if (!await readiness.verify(signal)) return
      const rows = await claimOutbox(pool, [DEMO_INTAKE_KIND, DEMO_REFERENCE_KIND, DEMO_QUOTE_KIND], BATCH)
      let reachable = true
      for (const row of rows) {
        if (reachable && !signal.aborted) reachable = await attempt(row, signal)
        else await releaseOutbox(pool, row.id)
      }
    },
    async lastQuotes(requestId, signal) {
      if (!await readiness.verify(signal)) return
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
