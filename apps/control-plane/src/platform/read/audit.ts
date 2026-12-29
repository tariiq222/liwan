import {
  PLATFORM_AUDIT_ACTOR_LABEL, PLATFORM_AUDIT_NAMED_SUBJECT_KINDS, PLATFORM_AUDIT_REASON_ACTIONS, PLATFORM_READ_PAGE_SIZE, platformAuditListInputSchema, platformAuditListSchema, platformCallListInputSchema, platformCallListSchema,
  type PlatformAuditListInput, type PlatformCallListInput,
} from '@liwan/commercial-contracts/platform/read'
import type { AuditEvent } from '@liwan/commercial-contracts'
import { listAudit } from '../../audit-feed.js'
import type { PlatformRoute } from '../routes.js'
import { instantOf, listAnswer, pageOffset } from './common.js'

const NAMED_KINDS: readonly string[] = PLATFORM_AUDIT_NAMED_SUBJECT_KINDS
const REASON_ACTIONS = new Set(PLATFORM_AUDIT_REASON_ACTIONS)
/** A subject is shown only when it is a record id: a uuid, or a staff account or platform user number. Any other subject can be typed text (an e-mail, an address). */
const SHOWN_SUBJECT = /^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|account:\d{1,18}|platform-user:\d{1,18}|platform-grant:[0-9a-f-]{36})$/

/**
 * The record a subject points to. Its name stays only for the platform's own records; a customer's name or an invoice number is
 * customer business data and is dropped (null) for every other kind. The ids stay: they are what the console links by.
 */
function subjectRefOf({ kind, name, customer_id, tenant_id, invoice_id }: AuditEvent['subject_ref']) {
  return { kind, name: NAMED_KINDS.includes(kind) ? name : null, customer_id, tenant_id, invoice_id }
}

function eventOf(event: AuditEvent) {
  return {
    id: event.id, actor: PLATFORM_AUDIT_ACTOR_LABEL.test(event.actor) ? event.actor : null, actor_name: event.actor_name, action: event.action,
    subject: SHOWN_SUBJECT.test(event.subject) ? event.subject : null, reason: REASON_ACTIONS.has(event.action) ? event.reason : null,
    subject_ref: subjectRefOf(event.subject_ref), created_at: event.created_at,
  }
}

const auditList: PlatformRoute<PlatformAuditListInput> = {
  name: 'audit.list',
  method: 'POST',
  pattern: /^\/v1\/platform\/audit$/,
  capability: 'audit.read',
  input: platformAuditListInputSchema,
  target: () => null,
  async handler({ pool, input }) {
    const feed = await listAudit(pool, input)
    return listAnswer(platformAuditListSchema, input.page, feed.items.map(eventOf), feed.total)
  },
}

type CallRow = { issuer: string | null; actor_subject: string | null; grant_id: string | null; id: string; actor_user_id: string; capability: string; method: string; route: string; target: string | null; result: string; status: number | null; code: string | null; created_at: Date }

/** The filters are optional: a null parameter matches every row. */
const CALLS_WHERE = `WHERE ($1::bigint IS NULL OR actor_user_id=$1) AND ($2::text IS NULL OR capability=$2) AND ($3::text IS NULL OR result=$3) AND ($4::text IS NULL OR route=$4)`

const callsList: PlatformRoute<PlatformCallListInput> = {
  name: 'audit.platform_calls',
  method: 'POST',
  pattern: /^\/v1\/platform\/audit\/platform-calls$/,
  capability: 'audit.read',
  input: platformCallListInputSchema,
  target: () => null,
  async handler({ pool, input }) {
    const filters = [input.actor_user_id ?? null, input.capability ?? null, input.result ?? null, input.route ?? null]
    const [page, count] = await Promise.all([
      pool.query<CallRow>(`SELECT issuer,actor_subject,grant_id,id,actor_user_id,capability,method,route,target,result,status,code,created_at FROM platform_audit_events ${CALLS_WHERE}
        ORDER BY created_at DESC,id DESC LIMIT ${PLATFORM_READ_PAGE_SIZE} OFFSET $5`, [...filters, pageOffset(input.page)]),
      pool.query<{ total: number }>(`SELECT count(*)::int AS total FROM platform_audit_events ${CALLS_WHERE}`, filters),
    ])
    const items = page.rows.map(row => ({
      issuer: row.issuer, actor_subject: row.actor_subject, grant_id: row.grant_id, id: row.id, actor_user_id: Number(row.actor_user_id), capability: row.capability, method: row.method, route: row.route, target: row.target,
      result: row.result, status: row.status, code: row.code, created_at: instantOf(row.created_at),
    }))
    return listAnswer(platformCallListSchema, input.page, items, count.rows[0]!.total)
  },
}

export const AUDIT_ROUTES: readonly PlatformRoute[] = [auditList, callsList]
