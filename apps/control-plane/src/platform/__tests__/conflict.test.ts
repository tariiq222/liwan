import type { Pool } from 'pg'
import { describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { CommercialHttpError } from '../../commercial/lifecycle.js'
import { call, freshUser, identityOf, signed, withdrawPath } from './helpers.js'

vi.mock('../../commercial/tenant-deletion.js', () => ({ withdrawDeletion: vi.fn(async () => { throw new CommercialHttpError('deletion_in_progress', 409) }) }))
vi.mock('../../commercial/tenant-deletion-read.js', async importOriginal => ({ ...await importOriginal<typeof import('../../commercial/tenant-deletion-read.js')>(), latestTenantDeletionRequest: vi.fn() }))

describe('a refusal raised by the route', () => {
  it('keeps its status and code and is audited as refused, not failed', async () => {
    const actor = freshUser(), customer = randomUUID()
    const identity = identityOf(actor), grantId = randomUUID()
    const audits: unknown[][] = []
    const pool = { query: vi.fn(async (text: string, values: unknown[] = []) => {
      if (text.includes('FROM platform_actors')) {
        expect(values).toEqual([identity.issuer, identity.subject, actor, 'workspaces.deletion.withdraw'])
        return { rowCount: 1, rows: [{ id: grantId, ...identity, capability: 'workspaces.deletion.withdraw' }] }
      }
      if (text.includes('service_nonces') || text.includes('FROM customers')) return { rowCount: 1, rows: [] }
      if (text.includes('INSERT INTO platform_audit_events')) { audits.push(values); return { rowCount: 1, rows: [] } }
      throw new Error(`unexpected SQL: ${text}`)
    }) } as unknown as Pool
    expect(await call(pool, signed({ path: withdrawPath(customer), actor, input: { reason: 'The customer asked us to stop' } }))).toEqual({ status: 409, data: { code: 'deletion_in_progress', message: 'deletion_in_progress' } })
    const row = (result: string, status: number | null, code: string | null) => [expect.any(String), actor, 'workspaces.deletion.withdraw', 'POST', 'workspaces.deletion.withdraw', customer, result, status, code, identity.issuer, identity.subject, grantId]
    expect(audits).toEqual([row('authorized', null, null), row('refused', 409, 'deletion_in_progress')])
  })
})
