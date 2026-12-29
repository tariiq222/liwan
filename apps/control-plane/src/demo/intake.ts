import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import type { DemoRefusal, DemoStart } from '@liwan/commercial-contracts'
import { completeOutbox, enqueueOutbox, leaseOutboxRow } from '../commercial/outbox.js'
import { transaction } from '../db.js'
import { raiseDemoAlert } from './alerts.js'
import { CrmError, submitRegistrationLead, type CrmClient, type RegistrationContact } from './crm-client.js'
import { clearVisitor, DEMO_INTAKE_KIND, lockAllocation, pendingReferenceAllowed, setReference } from './transitions.js'

// A submitted form becomes a lead (design 1.2, R1 to R3): the request and its outbox row are stored first, then the intake is asked,
// inline by `start` and again by the worker for as long as the row is pending.

export type IntakeJob = { requestId: string; outboxId: string }

/** R1: the request and its intake row in one transaction, the row already leased to the caller that asks the CRM right away. */
export async function createRequest(pool: Pool, emailKey: Buffer, input: DemoStart): Promise<IntakeJob> {
  const job = { requestId: randomUUID(), outboxId: randomUUID() }
  await transaction(pool, async client => {
    await client.query('INSERT INTO demo_requests(id,email_key,name,company,email,mobile,lang,page_url) VALUES($1,$2,$3,$4,$5,$6,$7,$8)',
      [job.requestId, emailKey, input.name, input.company, input.email, input.mobile, input.lang, input.page_url ?? null])
    await enqueueOutbox(client, { id: job.outboxId, kind: DEMO_INTAKE_KIND, aggregate_id: job.requestId, dedupe_key: 'intake', payload: { request_id: job.requestId } })
    await leaseOutboxRow(client, job.outboxId)
  })
  return job
}

/** What the visitor is told when the intake refuses the form for good; the field is the intake's, the control plane has checked the shape. */
const refusalOf = (field: string | undefined): DemoRefusal =>
  field === 'email' ? 'business_email_required' : field === 'phone' ? 'invalid_mobile' : 'validation_failed'

/**
 * R2 or R3: asks the intake for the lead of a pending request and settles the request and its outbox row. Returns the refusal of a
 * form the intake will never take. Throws `CrmError` when the intake could not answer: the row stays and is retried.
 */
export async function submitIntake(pool: Pool, crm: CrmClient, key: string, job: IntakeJob, signal?: AbortSignal): Promise<DemoRefusal | undefined> {
  const form = (await pool.query<RegistrationContact>(
    "SELECT name,company,email,mobile AS phone FROM demo_requests WHERE id=$1 AND intake_state='pending' AND purged_at IS NULL", [job.requestId])).rows[0]
  if (!form) {
    await completeOutbox(pool, job.outboxId)
    return
  }
  let leadId: number
  try {
    const receipt = await submitRegistrationLead(crm, key, form, signal)
    if (receipt === 'review') throw new CrmError('http_422', 'identity')
    leadId = receipt
  } catch (error) {
    if (!(error instanceof CrmError)) throw error
    if (error.code === 'http_404') await raiseDemoAlert(pool, 'crm_refused', error.code)
    if (error.code !== 'http_422') throw error
    if (error.field !== 'email' && error.field !== 'phone') console.error('[control-plane] demo intake refused the field %s', error.field ?? 'unnamed')
    await transaction(pool, async client => {
      const refused = await client.query("UPDATE demo_requests SET intake_state='refused' WHERE id=$1 AND intake_state='pending'", [job.requestId])
      if (refused.rowCount) await clearVisitor(client, [job.requestId])
      await completeOutbox(client, job.outboxId)
    })
    return refusalOf(error.field)
  }
  await transaction(pool, async client => {
    // The sweep that ends an older form of this lead holds the same lock: it sees this `pending`, or writes before it.
    await lockAllocation(client)
    const received = await client.query("UPDATE demo_requests SET intake_state='received', lead_id=$2 WHERE id=$1 AND intake_state='pending'", [job.requestId, leadId])
    if (received.rowCount && await pendingReferenceAllowed(client, job.requestId)) await setReference(client, job.requestId, 'pending')
    await completeOutbox(client, job.outboxId)
  })
}
