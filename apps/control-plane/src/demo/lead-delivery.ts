import type { Pool } from 'pg'
import { claimOutbox, completeOutbox, deferOutbox, failOutbox, releaseOutbox, type OutboxRow } from '../commercial/outbox.js'
import { raiseDemoAlert } from './alerts.js'
import { CrmError, type CrmClient, type LeadReference } from './crm-client.js'
import { submitIntake } from './intake.js'
import type { LeadDelivery } from './scheduler.js'
import { INTAKE_WINDOW_HOURS, type DemoSettings } from './settings.js'
import { DEMO_INTAKE_KIND, DEMO_QUOTE_KIND, DEMO_REFERENCE_KIND } from './transitions.js'

// The worker's side of the lead (design 5): pending intakes, reference writes and quote requests, from the shared outbox. A row holds
// ids only; what is sent is read from the demo tables at the time of sending.

const BATCH = 5
const REFERENCE_WINDOW_HOURS = 7 * 24
const REFERENCE_TITLE = 'تجربة النظام'
const SEATS_DETAIL = 'المقاعد ممتلئة'
const QUOTE_DETAIL = 'طلب عرض سعر'
const UNCONFIRMED_DETAIL = 'لم يُؤكَّد البريد'

type ReferenceView = {
  lead_id: number; state: LeadReference['state']; reported_at: Date; expires_at: Date | null
  confirmed: boolean; quoted: boolean; latest: boolean; pending: string[]
}
type QuoteView = { message: string | null; sent_at: Date | null; name: string | null; email: string; phone: string; company: string }

const requestOf = (row: OutboxRow) => (row.payload as { request_id: string }).request_id

/** Every demo was made from a confirmed form, so an end without a confirmation is the end of the form alone. */
function detailOf(view: ReferenceView): string | undefined {
  if (view.state === 'refused') return SEATS_DETAIL
  if (view.state === 'ended' && !view.confirmed) return UNCONFIRMED_DETAIL
  return view.quoted ? QUOTE_DETAIL : undefined
}

/** The worker's settings: the engine refuses to start a worker whose demo is on without the quote key. */
export function createLeadDelivery({ pool, crm, settings }: { pool: Pool; crm: CrmClient; settings: DemoSettings }): LeadDelivery {
  const { crmKey } = settings

  /**
   * Backs a row off, or ends it once its window has passed; `error` is a class, never a message. The owner is told when no further try
   * fits the window, so also about an intake that the sweep closes. A quote has no window of its own: it lasts as long as the fields.
   */
  async function postpone(row: OutboxRow, error: string): Promise<void> {
    const hours = row.kind === DEMO_INTAKE_KIND ? INTAKE_WINDOW_HOURS : row.kind === DEMO_REFERENCE_KIND ? REFERENCE_WINDOW_HOURS : null
    if (hours === null) return deferOutbox(pool, row.id, error)
    const { closed, last } = (await pool.query<{ closed: boolean; last: boolean }>(
      `SELECT now() >= $1::timestamptz + make_interval(hours => $2) AS closed,
              now() + least(power(2, $3::int), 60) * interval '1 minute' >= $1::timestamptz + make_interval(hours => $2) AS last`,
      [row.created_at, hours, row.attempts])).rows[0]!
    if (last) await raiseDemoAlert(pool, 'lead_window_closed', row.kind)
    if (closed) await failOutbox(pool, row.id, 'window_closed')
    else await deferOutbox(pool, row.id, error)
  }

  /** The newest state of the request, read in one statement with the rows it answers for: those are completed with it. */
  async function sendReference(row: OutboxRow, signal: AbortSignal, settled: Set<string>): Promise<void> {
    const id = requestOf(row)
    const view = (await pool.query<ReferenceView>(`SELECT r.lead_id, r.reference_state AS state, clock_timestamp() AS reported_at,
        (SELECT s.expires_at FROM demo_sessions s WHERE s.state='active' AND (s.request_id=r.id OR s.id IN (SELECT h.session_id FROM demo_handoffs h WHERE h.request_id=r.id))
           ORDER BY s.created_at DESC LIMIT 1) AS expires_at,
        r.verified_at IS NOT NULL AS confirmed,
        EXISTS(SELECT 1 FROM demo_quotes q WHERE q.request_id=r.id) AS quoted,
        NOT EXISTS(SELECT 1 FROM demo_requests o WHERE o.lead_id=r.lead_id AND o.id<>r.id AND o.reference_at > r.reference_at) AS latest,
        ARRAY(SELECT p.id::text FROM commercial_outbox p WHERE p.kind=$2 AND p.aggregate_id=r.id::text AND p.status='pending') AS pending
      FROM demo_requests r WHERE r.id=$1 AND r.reference_state IS NOT NULL`, [id, DEMO_REFERENCE_KIND])).rows[0]
    if (!view) return completeOutbox(pool, row.id)
    if (!view.latest) return failOutbox(pool, row.id, 'superseded')
    const detail = detailOf(view)
    const applied = await crm.putReference(crmKey, view.lead_id, {
      kind: 'demo', id, title: REFERENCE_TITLE, state: view.state, ...(detail ? { detail } : {}),
      ...(view.state === 'active' && view.expires_at ? { expires_at: view.expires_at.toISOString() } : {}),
      reported_at: view.reported_at.toISOString(),
    }, signal)
    // The workspace holds a newer time than this clock gives (a restored control plane): the next attempt carries a fresh one.
    if (!applied) return postpone(row, 'not_applied')
    await pool.query("UPDATE commercial_outbox SET status='done', processed_at=now() WHERE id=ANY($1::uuid[]) AND status='pending'", [view.pending])
    for (const done of view.pending) settled.add(done)
  }

  /** One quote to the quote intake; its text goes once the CRM has it. A form the intake will never take ends the row. */
  async function sendQuote(quoteId: string, outboxId: string, signal: AbortSignal): Promise<void> {
    const quote = (await pool.query<QuoteView>(
      'SELECT q.message,q.sent_at,r.name,r.email,r.mobile AS phone,r.company FROM demo_quotes q JOIN demo_requests r ON r.id=q.request_id WHERE q.id=$1', [quoteId])).rows[0]
    if (!quote || quote.sent_at) return completeOutbox(pool, outboxId)
    if (quote.name === null) {
      await failOutbox(pool, outboxId, 'window_closed')
      return raiseDemoAlert(pool, 'lead_window_closed', DEMO_QUOTE_KIND)
    }
    try {
      await crm.submitLead(settings.crmQuoteKey!, { name: quote.name, email: quote.email, phone: quote.phone, company: quote.company, ...(quote.message ? { message: quote.message } : {}) }, signal)
    } catch (error) {
      if (error instanceof CrmError && error.code === 'http_422') return failOutbox(pool, outboxId, error.code)
      throw error
    }
    await pool.query('UPDATE demo_quotes SET sent_at=now(), message=NULL WHERE id=$1', [quoteId])
    await completeOutbox(pool, outboxId)
  }

  async function send(row: OutboxRow, signal: AbortSignal, settled: Set<string>): Promise<void> {
    if (row.kind === DEMO_INTAKE_KIND) await submitIntake(pool, crm, crmKey, { requestId: requestOf(row), outboxId: row.id }, signal)
    else if (row.kind === DEMO_REFERENCE_KIND) await sendReference(row, signal, settled)
    else await sendQuote(row.dedupe_key, row.id, signal)
  }

  /** False when the CRM did not answer usefully: the pass stops there, so an outage costs the worker one timeout. */
  async function attempt(row: OutboxRow, signal: AbortSignal, settled: Set<string>): Promise<boolean> {
    try {
      await send(row, signal, settled)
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
      const settled = new Set<string>()
      let reachable = true
      for (const row of rows) {
        if (settled.has(row.id)) continue
        if (reachable && !signal.aborted) reachable = await attempt(row, signal, settled)
        else await releaseOutbox(pool, row.id)
      }
    },
    async lastQuotes(requestId, signal) {
      const unsent = await pool.query<{ id: string; dedupe_key: string }>(
        "SELECT id::text AS id, dedupe_key FROM commercial_outbox WHERE kind=$1 AND aggregate_id=$2 AND status='pending' ORDER BY created_at", [DEMO_QUOTE_KIND, requestId])
      for (const row of unsent.rows) {
        if (signal.aborted) return
        try { await sendQuote(row.dedupe_key, row.id, signal) }
        catch (error) {
          if (!(error instanceof CrmError)) throw error
          return
        }
      }
    },
  }
}
