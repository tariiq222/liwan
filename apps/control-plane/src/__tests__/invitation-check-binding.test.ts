import { describe, expect, it, vi } from 'vitest'
import type { Pool } from 'pg'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { verifiedAcceptTenant } from '../commercial/invitation-http.js'

const tenant = 'b1f0d3a4-0000-4000-8000-000000000001'
const ip = '203.0.113.7'
const path = '/v1/invitations/check'
const service = { issuer: 'liwan-web', key: 'k'.repeat(40) }
const headers = () => ({ 'x-liwan-tenant': tenant, 'x-liwan-client-ip': ip,
  ...signServiceRequest({ method: 'POST', path, body: `liwan-invitation-accept:${tenant}\n${ip}\n`, actor: 'anonymous', anonymous: true, ...service }) })

describe('workspace-bound invitation pre-check identity', () => {
  it('verifies the host binding and signed visitor address for the check path', async () => {
    const query = vi.fn(async () => ({ rows: [{ id: tenant }] }))
    expect(await verifiedAcceptTenant({ query } as unknown as Pool, headers(), service, path)).toEqual({ tenant_id: tenant, client_address: ip })
    expect(query).toHaveBeenCalledOnce()
  })
  it('refuses missing, altered, unsigned, wrong-path or unknown tenant bindings', async () => {
    const query = vi.fn(async () => ({ rows: [] }))
    const pool = { query } as unknown as Pool
    for (const proof of [{}, { 'x-liwan-tenant': tenant }, { ...headers(), 'x-liwan-tenant': 'bad' }, { ...headers(), 'x-liwan-client-ip': '203.0.113.8' }]) {
      expect(await verifiedAcceptTenant(pool, proof, service, path)).toBeNull()
    }
    expect(query).not.toHaveBeenCalled()
    expect(await verifiedAcceptTenant(pool, headers(), service, '/v1/invitations/accept')).toBeNull()
    expect(query).not.toHaveBeenCalled()
    expect(await verifiedAcceptTenant(pool, headers(), service, path)).toBeNull()
    expect(query).toHaveBeenCalledOnce()
  })
})
