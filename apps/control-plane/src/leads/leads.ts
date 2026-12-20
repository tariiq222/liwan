import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import {
  LEAD_PAGE_SIZE, leadAssigneeListSchema, leadDetailSchema, leadListSchema,
  type LeadAssigneeList, type LeadAssigneeQuery, type LeadDetail, type LeadList, type LeadListQuery, type LeadUpdateBody,
} from '@liwan/commercial-contracts'
import { AdminAuthError, actorName } from '../admin-auth/accounts.js'
import { accountCapabilities } from '../admin-auth/grants.js'
import { rolesGranting } from '../admin-auth/roles.js'
import { transaction } from '../db.js'

// The vendor view of `public_contact_requests`: the website's contact requests worked as leads. Every filter is a bound
// parameter. An update writes its audit row in the same transaction and never copies personal data into it.

const contains = (value: string) => `%${value.replace(/[\\%_]/g, '\\$&')}%`
const iso = (value: Date) => value.toISOString()

const SELECT = `SELECT r.id, r.created_at, r.updated_at, r.name, r.email, r.company, r.mobile, r.users, r.message, r.lang, r.utm, r.status, r.revision,
    r.assigned_to, a.display_name AS assignee_name
  FROM public_contact_requests r
  LEFT JOIN vendor_accounts a ON a.id = r.assigned_to`

type Row = {
  id: string; created_at: Date; updated_at: Date; name: string; email: string; company: string | null; mobile: string | null; users: number | null
  message: string; lang: 'ar' | 'en'; utm: Record<string, string>; status: LeadDetail['status']; revision: number
  assigned_to: string | null; assignee_name: string | null
}

const listItem = (row: Row) => ({
  id: row.id, created_at: iso(row.created_at), updated_at: iso(row.updated_at), name: row.name, company: row.company, users: row.users, status: row.status,
  assignee: row.assigned_to ? { id: Number(row.assigned_to), display_name: row.assignee_name ?? '' } : null,
})
const detail = (row: Row): LeadDetail => leadDetailSchema.parse({
  ...listItem(row), email: row.email, mobile: row.mobile, message: row.message, lang: row.lang, utm: row.utm, revision: row.revision,
})

export async function listLeads(pool: Pool, query: LeadListQuery): Promise<LeadList> {
  const params: unknown[] = []
  const conditions: string[] = []
  const bind = (sql: string, value: unknown) => { params.push(value); return sql.replaceAll('$N', `$${params.length}`) }
  if (query.status) conditions.push(bind('r.status = $N', query.status))
  if (query.assignee === 'unassigned') conditions.push('r.assigned_to IS NULL')
  else if (query.assignee) conditions.push(bind('r.assigned_to = ($N::text)::bigint', query.assignee))
  if (query.q) conditions.push(bind('(r.name ILIKE $N OR r.company ILIKE $N OR r.email ILIKE $N OR r.mobile ILIKE $N)', contains(query.q)))
  const where = conditions.length ? `WHERE ${conditions.join(' AND ')}` : ''
  const [page, count] = await Promise.all([
    pool.query<Row>(`${SELECT} ${where} ORDER BY r.created_at DESC, r.id DESC LIMIT ${LEAD_PAGE_SIZE} OFFSET $${params.length + 1}`, [...params, ((query.page ?? 1) - 1) * LEAD_PAGE_SIZE]),
    pool.query(`SELECT count(*)::int AS total FROM public_contact_requests r ${where}`, params),
  ])
  return leadListSchema.parse({ items: page.rows.map(listItem), total: count.rows[0].total })
}

export async function getLead(pool: Pick<Pool, 'query'>, id: string): Promise<LeadDetail> {
  const row = (await pool.query<Row>(`${SELECT} WHERE r.id = $1`, [id])).rows[0]
  if (!row) throw new AdminAuthError(404, 'not_found')
  return detail(row)
}

/**
 * Active accounts that hold the leads grant, by display name only. With `filter` also every account that still has a lead assigned,
 * so the list can be filtered by someone who lost the grant or was disabled; assigning to them stays refused.
 */
export async function listAssignees(pool: Pool, scope: LeadAssigneeQuery['for'] = 'assign'): Promise<LeadAssigneeList> {
  const eligible = `(a.status = 'active' AND EXISTS (SELECT 1 FROM vendor_account_roles r WHERE r.account_id = a.id AND r.role = ANY($1::text[])))`
  const holder = scope === 'filter' ? ' OR EXISTS (SELECT 1 FROM public_contact_requests l WHERE l.assigned_to = a.id)' : ''
  const rows = (await pool.query(`SELECT a.id, a.display_name FROM vendor_accounts a WHERE ${eligible}${holder}
    ORDER BY a.display_name, a.id`, [rolesGranting('vendor.leads.manage')])).rows
  return leadAssigneeListSchema.parse({ items: rows.map(row => ({ id: Number(row.id), display_name: row.display_name })) })
}

async function assertAssignable(client: PoolClient, accountId: number): Promise<void> {
  const held = await accountCapabilities(client, accountId, true)
  if (!held?.includes('vendor.leads.manage')) throw new AdminAuthError(422, 'invalid')
}

/** Changes the status and/or assignee of a lead. A stale revision is a 409; a change that changes nothing writes no audit row. */
export async function updateLead(pool: Pool, actor: number, id: string, body: LeadUpdateBody): Promise<LeadDetail> {
  return transaction(pool, async client => {
    const current = (await client.query<Row>(`${SELECT} WHERE r.id = $1 FOR UPDATE OF r`, [id])).rows[0]
    if (!current) throw new AdminAuthError(404, 'not_found')
    if (current.revision !== body.revision) throw new AdminAuthError(409, 'conflict')
    const status = body.status ?? current.status
    const assignee = body.assignee_id === undefined ? (current.assigned_to === null ? null : Number(current.assigned_to)) : body.assignee_id
    const before = current.assigned_to === null ? null : Number(current.assigned_to)
    if (status === current.status && assignee === before) return detail(current)
    if (assignee !== null && assignee !== before) await assertAssignable(client, assignee)
    await client.query('UPDATE public_contact_requests SET status=$2, assigned_to=$3, revision=revision+1, updated_at=now() WHERE id=$1', [id, status, assignee])
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(), actorName({ id: actor }), 'lead.updated', id, 'Lead status or assignee changed',
        JSON.stringify({ from_status: current.status, to_status: status, from_assignee: before, to_assignee: assignee })])
    return getLead(client, id)
  })
}
