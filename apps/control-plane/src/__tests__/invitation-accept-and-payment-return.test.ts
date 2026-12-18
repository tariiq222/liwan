import { describe, expect, it, vi } from 'vitest'
import type { Pool, PoolClient } from 'pg'
import { invitationPublicHttp } from '../commercial/invitation-http.js'
import { verifyReturnedAttempt } from '../commercial/payments.js'
import type { PaymentAdapter } from '../commercial/payment-adapter.js'

describe('invitationPublicHttp accept and check responses', () => {
  it('returns the accepted admin login and invite mode for a standard invitation', async () => {
    const client = {
      query: vi.fn(async (sql: string) => {
        if (sql.includes('UPDATE admin_invitations SET consumed_at=now()')) {
          return { rowCount: 1, rows: [{ tenant_id: 'tenant-1', admin_login: 'founder@acme.sa', customer_id: 'cust-1', delivery_status: 'sent' }] }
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

    expect(res).toEqual({ status: 200, data: { ok: true, login: 'founder@acme.sa', mode: 'invite' } })
    expect(setPassword).toHaveBeenCalledWith(expect.objectContaining({
      tenant_id: 'tenant-1',
      admin_login: 'founder@acme.sa',
      remember_device: false,
    }))
  })

  it('requests a remembered device and consumes+scrubs setup_draft for a founder handoff invitation', async () => {
    const queries: string[] = []
    const client = {
      query: vi.fn(async (sql: string) => {
        queries.push(sql)
        if (sql.includes('UPDATE admin_invitations SET consumed_at=now()')) {
          return { rowCount: 1, rows: [{ tenant_id: 'tenant-1', admin_login: 'founder@acme.sa', customer_id: 'cust-1', delivery_status: 'handoff' }] }
        }
        if (sql.includes('SET setup_draft = NULL')) {
          return {
            rowCount: 1,
            rows: [{ setup_draft: { city: 'Riyadh', vat: '300000000000003', team_emails: ['team@acme.sa'] } }],
          }
        }
        return { rowCount: 0, rows: [] }
      }),
      release: vi.fn(),
    } as unknown as PoolClient
    const pool = { connect: vi.fn(async () => client) } as unknown as Pool
    const setPassword = vi.fn(async () => ({ user_id: 2, device_token: 'device-tok-123' }))

    const res = await invitationPublicHttp(pool, {
      method: 'POST',
      pathname: '/v1/invitations/accept',
      raw: JSON.stringify({ token: 't'.repeat(43), password: 'a-strong-password-123' }),
      tenant: 'tenant-1',
      setPassword,
    })

    expect(res).toEqual({
      status: 200,
      data: {
        ok: true,
        login: 'founder@acme.sa',
        mode: 'founder',
        device_token: 'device-tok-123',
        setup_draft: { city: 'Riyadh', vat: '300000000000003', team_emails: ['team@acme.sa'] },
      },
    })
    expect(setPassword).toHaveBeenCalledWith(expect.objectContaining({
      tenant_id: 'tenant-1',
      admin_login: 'founder@acme.sa',
      remember_device: true,
    }))
    expect(queries.some(sql => sql.includes('SET setup_draft = NULL'))).toBe(true)
  })

  it('reports check mode and setup draft presence only for usable invitations', async () => {
    const runCheck = async (rows: unknown[]) => {
      const pool = { query: vi.fn(async () => ({ rowCount: rows.length, rows })) } as unknown as Pool
      return invitationPublicHttp(pool, {
        method: 'POST',
        pathname: '/v1/invitations/check',
        raw: JSON.stringify({ token: 't'.repeat(43) }),
      })
    }

    expect(await runCheck([])).toEqual({ status: 200, data: { usable: false } })
    expect(await runCheck([{ delivery_status: 'sent', has_setup_draft: false }])).toEqual({
      status: 200,
      data: { usable: true, mode: 'invite' },
    })
    expect(await runCheck([{ delivery_status: 'handoff', has_setup_draft: false }])).toEqual({
      status: 200,
      data: { usable: true, mode: 'founder' },
    })
    expect(await runCheck([{ delivery_status: 'handoff', has_setup_draft: true }])).toEqual({
      status: 200,
      data: { usable: true, mode: 'founder', has_setup_draft: true },
    })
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
