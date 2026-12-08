import type { Pool } from 'pg'
import { expect, it, vi } from 'vitest'
import { handlers, type AuthContext } from '../route-handlers.js'

const webauthn = vi.hoisted(() => ({ finishAuthentication: vi.fn(), consumeChallenge: vi.fn() }))
vi.mock('../webauthn.js', async (original) => ({ ...await original<typeof import('../webauthn.js')>(), ...webauthn }))

it('refuses step-up and writes no success audit if logout commits after session resolution', async () => {
  const now = new Date()
  let revoked = false
  const audit: unknown[] = []
  const query = vi.fn(async (sql: string, params: unknown[] = []) => {
    if (sql.includes('FROM vendor_sessions s')) return { rows: revoked ? [] : [{ account_id: '1', expires_at: new Date(now.getTime() + 3600_000), last_seen_at: now, step_up_at: null }] }
    if (sql.includes('SET revoked_at=')) { revoked = true; return { rowCount: 1 } }
    if (sql.includes('SET step_up_at=')) return { rowCount: revoked ? 0 : 1 }
    if (sql.startsWith('INSERT INTO audit_events')) audit.push(params[2])
    return { rows: [] }
  })
  const pool = { connect: async () => ({ query, release() {} }) } as unknown as Pool
  const ctx = { pool, now, headers: { 'x-liwan-session': `1.${'a'.repeat(43)}` }, ip: '127.0.0.1',
    config: {} as AuthContext['config'], admin: {} as AuthContext['admin'], lib: {} as AuthContext['lib'] }
  webauthn.consumeChallenge.mockResolvedValue({ accountId: 1 })
  webauthn.finishAuthentication.mockImplementation(async () => {
    await expect(handlers.logout(ctx)).resolves.toMatchObject({ status: 204 })
    return { accountId: 1 }
  })
  await expect(handlers.stepUpVerify(ctx, { challenge_id: 'fixture', response: {} })).rejects.toMatchObject({ status: 401, code: 'auth_failed' })
  expect(query.mock.calls.some(([sql]) => sql.includes('SET step_up_at='))).toBe(true)
  expect(audit).toEqual(['auth.signed_out'])
})
