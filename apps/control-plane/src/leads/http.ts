import type { Pool } from 'pg'
import { z } from 'zod'
import { leadAssigneeQuerySchema, leadListQuerySchema, leadUpdateBodySchema, type VendorCapability } from '@liwan/commercial-contracts'
import { AdminAuthError } from '../admin-auth/accounts.js'
import { getLead, listAssignees, listLeads, updateLead } from './leads.js'

type Auth = { actor: number; capabilities: VendorCapability[]; stepUpFresh: boolean; method: string }
type Input = { method: string; pathname: string; search: string; raw: string; auth: Auth; requireCapability: (auth: Auth, capability: VendorCapability) => void; fail: (status: number, code: string) => Error }
type Result = { status: number; data: unknown }

const LEAD_ID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'

/** Returns null when the route is outside the leads inbox. Every route needs the leads grant; none needs a step-up (the audit row is the record). */
export async function leadsHttp(pool: Pool, input: Input): Promise<Result | null> {
  const { method, pathname, auth } = input
  const one = new RegExp(`^/v1/leads/(${LEAD_ID})$`).exec(pathname)
  const isList = pathname === '/v1/leads'
  const isAssignees = pathname === '/v1/leads/assignees'
  if (!isList && !isAssignees && !one) return null
  input.requireCapability(auth, 'vendor.leads.manage')
  try {
    if (isList || isAssignees) {
      if (method !== 'GET') throw input.fail(404, 'not_found')
      const params = Object.fromEntries(new URLSearchParams(input.search))
      if (isAssignees) {
        const scope = leadAssigneeQuerySchema.safeParse(params)
        if (!scope.success) throw input.fail(422, 'invalid')
        return { status: 200, data: await listAssignees(pool, scope.data.for) }
      }
      const query = leadListQuerySchema.safeParse(params)
      if (!query.success) throw input.fail(422, 'invalid')
      return { status: 200, data: await listLeads(pool, query.data) }
    }
    if (method === 'GET') return { status: 200, data: await getLead(pool, one![1]!) }
    if (method !== 'PATCH') throw input.fail(404, 'not_found')
    let json: unknown
    try { json = JSON.parse(input.raw) } catch { throw input.fail(422, 'invalid') }
    const body = leadUpdateBodySchema.safeParse(json)
    if (!body.success) throw input.fail(422, 'invalid')
    return { status: 200, data: await updateLead(pool, auth.actor, one![1]!, body.data) }
  } catch (error) {
    if (error instanceof AdminAuthError) throw input.fail(error.status, error.code)
    // A ZodError here is a response that left the contract: our fault, not the caller's.
    if (error instanceof z.ZodError) throw input.fail(503, 'admin_unavailable')
    throw error
  }
}
