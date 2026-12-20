import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { CHANGE_REQUEST_DAY_LIMIT, CHANGE_REQUEST_OPEN_LIMIT, changeRequestReceiptSchema, type ChangeRequestBody, type ChangeRequestReceipt } from '@liwan/commercial-contracts'
import { CommercialHttpError } from '../commercial/http-error.js'
import { digestOf } from '../commercial/digest.js'
import { enqueueOutbox } from '../commercial/outbox.js'
import { assertCustomerNotRetiring } from '../commercial/tenant-deletion-read.js'
import { transaction } from '../db.js'
import { CONTACT_NOTICE_KIND } from '../public-site/contact-requests.js'

// A tenant asks for a subscription change; it never makes or prices one. The request is a lead under the tenant's customer, sent to the
// sales inbox with the owner's notice in the same transaction. Repeats and floods are decided in the database under the customer's row lock.

/** The name a lead carries is at most this long; a longer company name is cut. */
const LEAD_NAME_MAX = 120
type Row = { id: string; status: ChangeRequestReceipt['status']; created_at: Date; request_digest: string }
const receipt = (row: Row) => changeRequestReceiptSchema.parse({ id: row.id, status: row.status, created_at: row.created_at.toISOString() })

/** 201 for a new request, 200 for a replay of the same key and body; the same key with another body is a 409. */
export async function storeChangeRequest(pool: Pool, input: { customerId: string; actor: string; body: ChangeRequestBody }): Promise<{ status: 200 | 201; data: ChangeRequestReceipt }> {
  const { idempotency_key: key, topics, message, lang, requested } = input.body
  const request = { topics, ...(requested ? { requested } : {}) }
  const digest = digestOf({ topics, message, lang, requested: requested ?? null })
  return transaction(pool, async client => {
    const customer = (await client.query('SELECT id,name,admin_name,admin_login FROM customers WHERE id=$1 FOR UPDATE', [input.customerId])).rows[0]
    if (!customer) throw new CommercialHttpError('not_found', 404)
    // The route checked before this transaction; a deletion that started since is seen here, under the customer's lock.
    await assertCustomerNotRetiring(client, input.customerId)
    const same = (await client.query<Row>('SELECT id,status,created_at,request_digest FROM public_contact_requests WHERE customer_id=$1 AND idempotency_key=$2', [input.customerId, key])).rows[0]
    if (same) {
      if (same.request_digest !== digest) throw new CommercialHttpError('idempotency_conflict', 409)
      return { status: 200, data: receipt(same) }
    }
    // The vendor answers an administrator by the address on record: a company without one cannot be answered.
    if (!customer.admin_login) throw new CommercialHttpError('admin_login_required', 409)
    const held = (await client.query(`SELECT count(*) FILTER (WHERE status IN ('new','contacted','qualified'))::int AS open,
        count(*) FILTER (WHERE created_at > now() - interval '24 hours')::int AS recent
      FROM public_contact_requests WHERE customer_id=$1 AND source='tenant_change'`, [input.customerId])).rows[0]
    if (held.open >= CHANGE_REQUEST_OPEN_LIMIT || held.recent >= CHANGE_REQUEST_DAY_LIMIT) throw new CommercialHttpError('too_many_requests', 429)
    const id = randomUUID()
    const row = (await client.query<Row>(`INSERT INTO public_contact_requests(id,name,email,company,users,message,lang,source,customer_id,request,idempotency_key,request_digest)
      VALUES($1,$2,$3,$4,$5,$6,$7,'tenant_change',$8,$9,$10,$11) RETURNING id,status,created_at,request_digest`,
    [id, (customer.admin_name ?? customer.name).slice(0, LEAD_NAME_MAX), customer.admin_login, customer.name, requested?.users ?? null, message, lang, input.customerId, JSON.stringify(request), key, digest])).rows[0]!
    await enqueueOutbox(client, { kind: CONTACT_NOTICE_KIND, aggregate_id: id, dedupe_key: id, payload: { request_id: id } })
    // Ids and topics only: never the message, the address or a name.
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(), input.actor, 'lead.change_requested', id, 'The tenant asked for a subscription change', JSON.stringify({ customer_id: input.customerId, topics })])
    return { status: 201, data: receipt(row) }
  })
}
