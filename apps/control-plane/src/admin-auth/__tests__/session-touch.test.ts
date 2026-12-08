import type { PoolClient } from 'pg'
import { expect, it, vi } from 'vitest'
import { ABSOLUTE_MS, IDLE_MS, resolveSession } from '../sessions.js'

const now = new Date('2026-11-01T10:00:00Z')
const value = `1.${'a'.repeat(43)}`
const row = (age: number, expiresAt = new Date(now.getTime() + ABSOLUTE_MS)) => ({
  account_id: '1', last_seen_at: new Date(now.getTime() - age), expires_at: expiresAt, step_up_at: now,
})
function database() {
  const query = vi.fn<(text: string, params?: unknown[]) => Promise<{ rows: ReturnType<typeof row>[] }>>()
  return { query, client: { query } as unknown as PoolClient }
}

it.each([0, 59_999, 60_000])('resolves a %d ms old session with one unlocked read and no writes', async age => {
  const { query, client } = database()
  query.mockResolvedValueOnce({ rows: [row(age)] })
  await expect(resolveSession(client, value, now)).resolves.toMatchObject({ accountId: 1, stepUpFresh: true })
  expect(query).toHaveBeenCalledOnce()
  expect(query.mock.calls[0][0]).toMatch(/^SELECT/)
  expect(query.mock.calls[0][0]).not.toContain('FOR UPDATE')
})

it('touches an older valid session with a guarded update', async () => {
  const { query, client } = database()
  query.mockResolvedValueOnce({ rows: [row(60_001)] }).mockResolvedValueOnce({ rows: [row(0)] })
  await expect(resolveSession(client, value, now)).resolves.toMatchObject({ accountId: 1 })
  expect(query).toHaveBeenCalledTimes(2)
  const [sql, params] = query.mock.calls[1]
  expect(sql).toContain('s.revoked_at IS NULL AND s.expires_at>$2 AND s.last_seen_at>$4 AND s.last_seen_at<$5')
  expect(params).toEqual([expect.any(String), now, 1, new Date(now.getTime() - IDLE_MS - 60_000), new Date(now.getTime() - 60_000)])
})

it.each([row(IDLE_MS + 60_000), row(IDLE_MS + 61_000), row(1, now)])('refuses idle expiry at and after the grace boundary and absolute expiry inside the touch interval', async expired => {
  const { query, client } = database()
  query.mockResolvedValueOnce({ rows: [expired] })
  await expect(resolveSession(client, value, now)).rejects.toMatchObject({ code: 'auth_failed' })
  expect(query).toHaveBeenCalledOnce()
})

it('keeps the session live at t+30m after an unpersisted t+59s request', async () => {
  const { query, client } = database()
  query.mockResolvedValueOnce({ rows: [row(60_001)] }).mockResolvedValueOnce({ rows: [row(0)] })
    .mockResolvedValueOnce({ rows: [row(0)] }).mockResolvedValueOnce({ rows: [row(0)] }).mockResolvedValueOnce({ rows: [row(-IDLE_MS)] })
  await expect(resolveSession(client, value, now)).resolves.toMatchObject({ accountId: 1 })
  await expect(resolveSession(client, value, new Date(now.getTime() + 59_000))).resolves.toMatchObject({ accountId: 1 })
  expect(query).toHaveBeenCalledTimes(3)
  await expect(resolveSession(client, value, new Date(now.getTime() + IDLE_MS))).resolves.toMatchObject({ accountId: 1 })
  expect(query).toHaveBeenCalledTimes(5)
})

it('keeps a session live for 59 s past the stored idle deadline but not beyond the grace boundary', async () => {
  const { query, client } = database()
  query.mockResolvedValueOnce({ rows: [row(IDLE_MS + 59_000)] }).mockResolvedValueOnce({ rows: [row(0)] })
  await expect(resolveSession(client, value, now)).resolves.toMatchObject({ accountId: 1 })
  expect(query).toHaveBeenCalledTimes(2)
})

it('does not accept a stale read if the session was revoked before the touch', async () => {
  const { query, client } = database()
  query.mockResolvedValueOnce({ rows: [row(60_001)] }).mockResolvedValue({ rows: [] })
  await expect(resolveSession(client, value, now)).rejects.toMatchObject({ code: 'auth_failed' })
  expect(query).toHaveBeenCalledTimes(3)
})

it('accepts a concurrent touch without a second write', async () => {
  const { query, client } = database()
  query.mockResolvedValueOnce({ rows: [row(60_001)] }).mockResolvedValueOnce({ rows: [] }).mockResolvedValueOnce({ rows: [row(0)] })
  await expect(resolveSession(client, value, now)).resolves.toMatchObject({ accountId: 1 })
  expect(query.mock.calls[2][0]).toBe(query.mock.calls[0][0])
})
