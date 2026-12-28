import { describe, expect, it, vi } from 'vitest'
import type { Pool, PoolClient } from 'pg'
import { invitationPublicHttp } from '../commercial/invitation-http.js'
import { verifyReturnedAttempt } from '../commercial/payments.js'
import type { PaymentAdapter } from '../commercial/payment-adapter.js'

describe('invitationPublicHttp accept and check responses', () => {
  it('returns the accepted admin login', async () => {
    const client = {
      query: vi.fn(async (sql: string) => {
        if (sql.includes('UPDATE admin_invitations SET consumed_at=now()')) {
          return { rowCount: 1, rows: [{ tenant_id: 'tenant-1', admin_login: 'founder@acme.sa' }] }
        }
        return { rowCount: 0, rows: [] }
      }),
      release: vi.fn(),
    } as unknown as PoolClient
    const pool = { connect: vi.fn(async () => client) } as unknown as Pool
    const setPassword = vi.fn(async () => {})

    const res = await invitationPublicHttp(pool, {
      method: 'POST',
      pathname: '/v1/invitations/accept',
      raw: JSON.stringify({ token: 't'.repeat(43), password: 'a-strong-password-123' }),
      tenant: 'tenant-1',
      setPassword,
    })

    expect(res).toEqual({ status: 200, data: { ok: true, login: 'founder@acme.sa' } })
    expect(setPassword).toHaveBeenCalledWith(expect.objectContaining({
      tenant_id: 'tenant-1',
      admin_login: 'founder@acme.sa',
    }))
  })

  it('reports only whether an invitation is usable', async () => {
    const runCheck = async (rows: unknown[]) => {
      const pool = { query: vi.fn(async () => ({ rowCount: rows.length, rows })) } as unknown as Pool
      return invitationPublicHttp(pool, {
        method: 'POST',
        pathname: '/v1/invitations/check',
        raw: JSON.stringify({ token: 't'.repeat(43) }),
        tenant: 'tenant-1',
      })
    }

    expect(await runCheck([])).toEqual({ status: 200, data: { usable: false } })
    expect(await runCheck([{ '?column?': 1 }])).toEqual({ status: 200, data: { usable: true } })
  })
})

describe('verifyReturnedAttempt response', () => {
  it.each(['redirected', 'pending', 'succeeded', 'failed', 'canceled'] as const)(
    'returns attempt_status=%s alongside order payment and fulfillment state',
    async (attemptStatus) => {
      const pool = {
        query: vi.fn(async (sql: string) => {
          if (sql.startsWith('SELECT 1 FROM payment_attempts')) return { rowCount: 1, rows: [{}] }
          if (sql.startsWith('UPDATE payment_attempts SET updated_at=now()')) return { rowCount: 0, rows: [] }
          if (sql.includes('a.status AS attempt_status')) {
            return {
              rowCount: 1,
              rows: [{
                id: 'order-1',
                payment_state: attemptStatus === 'succeeded' ? 'paid' : 'awaiting_payment',
                fulfillment_state: attemptStatus === 'succeeded' ? 'queued' : 'not_started',
                attempt_status: attemptStatus,
              }],
            }
          }
          throw new Error(`unexpected query: ${sql}`)
        }),
      } as unknown as Pool

      const result = await verifyReturnedAttempt(pool, {
        attempt_id: 'attempt-1',
        customer_id: 'cust-1',
        adapter: {} as PaymentAdapter,
      })

      expect(result).toEqual({
        order_id: 'order-1',
        payment_state: attemptStatus === 'succeeded' ? 'paid' : 'awaiting_payment',
        fulfillment_state: attemptStatus === 'succeeded' ? 'queued' : 'not_started',
        attempt_status: attemptStatus,
      })
    },
  )
})
