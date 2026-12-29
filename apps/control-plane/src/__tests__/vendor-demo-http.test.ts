import { Readable } from 'node:stream'
import type { Pool } from 'pg'
import { beforeEach, expect, it } from 'vitest'
import { createApp } from '../http.js'
import { mockSessionQuery, signMock } from './helpers/vendor-session.js'

const slug = 'demo-012345abcdef'
const sessionId = 'b47e7fb5-e5e3-4baf-bd2b-f8f082968170'
const key = 'demo-staff-test-key-'.repeat(3)
const config = { installationId: 'staff-demo-test', key, inventoryPath: '/unused', stateDir: '/unused', repositoryRoot: '/unused', python: 'python3' }
let roles: string[], fresh: boolean, active: boolean, revokeBeforeWrite: boolean
let statements: { sql: string; params: unknown[] }[]
let listRows: Record<string, unknown>[]
const date = new Date('2026-12-30T12:00:00Z')
const client = { release() {}, async query(sql: string, params: unknown[] = []) {
  statements.push({ sql, params })
  const session = mockSessionQuery(sql, params)
  if (session) {
    if (sql.includes('FROM vendor_sessions') && !fresh) session.rows[0]!.step_up_at = null
    return session
  }
  if (sql.startsWith('SELECT 1 FROM vendor_accounts')) return { rows: [{}], rowCount: 1 }
  if (sql.startsWith('SELECT role FROM vendor_account_roles')) return { rows: (revokeBeforeWrite && statements.some(row => row.sql.includes('FOR SHARE')) ? [] : roles).map(role => ({ role })), rowCount: roles.length }
  if (sql.startsWith('INSERT INTO service_nonces')) return { rows: [{}], rowCount: 1 }
  if (sql.startsWith('SELECT id,expires_at FROM demo_sessions')) return { rows: [{ id: sessionId, expires_at: date }], rowCount: 1 }
  if (sql.startsWith('UPDATE demo_sessions SET state=')) { const rowCount = active ? 1 : 0; active = false; return { rows: [], rowCount } }
  if (['BEGIN', 'COMMIT', 'ROLLBACK'].includes(sql) || sql.startsWith('DELETE FROM service_nonces') || sql.startsWith('UPDATE vendor_sessions') || sql.startsWith('UPDATE demo_handoffs') || sql.startsWith('INSERT INTO audit_events')) return { rows: [], rowCount: 1 }
  if (sql.includes('WITH found AS')) return { rows: listRows, rowCount: listRows.length }
  throw new Error('unexpected SQL: ' + sql)
} }
const pool = { connect: async () => client, query: client.query.bind(client) } as unknown as Pool
const server = createApp(pool, config)
async function call(method = 'GET', path = '/v1/demos', input?: unknown, signed = true) {
  const body = input === undefined ? '' : JSON.stringify(input)
  const req = Object.assign(Readable.from(body ? [body] : []), { url: path, method, headers: signed ? signMock({ method, path, body, actor: 7, issuer: config.installationId, key }) : {}, socket: { remoteAddress: '127.0.0.1' } })
  return new Promise<{ status: number; body: any }>(resolve => {
    let status = 0
    const res = { writeHead(value: number) { status = value }, end(value?: string) { resolve({ status, body: value ? JSON.parse(value) : null }) } }
    server.emit('request', req, res)
  })
}
const stop = (extra: Record<string, unknown> = {}) => call('POST', `/v1/demos/${slug}/drop`, { confirm_slug: slug, reason: 'Abusive bulk upload', ...extra })
beforeEach(() => { roles = ['operations']; fresh = true; active = true; revokeBeforeWrite = false; statements = []; listRows = [{ total: 26, used: 2, slug: null }] })

it('lists operational data for operations and owner, keeps totals on empty pages, and binds the offset', async () => {
  for (const role of ['operations', 'owner']) {
    roles = [role]
    expect(await call('GET', '/v1/demos?page=3')).toEqual({ status: 200, body: { items: [], total: 26, page: 3, page_size: 25, capacity: { used: 2, limit: null } } })
  }
  expect(statements.find(row => row.sql.includes('WITH found AS'))?.params).toEqual([50])
})
it('rejects anonymous and unauthorized roles without reading demos or ending one', async () => {
  expect((await call('GET', '/v1/demos', undefined, false)).status).toBe(401)
  for (const role of ['support', 'finance', 'sales_manager', 'product']) {
    roles = [role]
    expect((await call()).status).toBe(403)
    expect((await stop()).status).toBe(403)
  }
  expect(statements.some(row => row.sql.includes('demo_sessions'))).toBe(false)
})
it('projects cleanup status without leaking CRM, visitor fields, session handles or error strings', async () => {
  listRows = [{ total: 1, used: 1, slug, state: 'dropping', created_at: date, expires_at: date, extended_count: 0, lead_id: 3, cleanup: 'retrying',
    email: 'private@example.test', host: 'private.example.test', status_handle: 'private-handle', last_error: 'private-error' }]
  expect(await call()).toEqual({ status: 200, body: { total: 1, page: 1, page_size: 25, capacity: { used: 1, limit: null }, items: [
    { slug, state: 'dropping', created_at: date.toISOString(), expires_at: date.toISOString(), extended_count: 0, cleanup: 'retrying' },
  ] } })
})
it('treats an invalid stored lifecycle response as service unavailability', async () => {
  listRows = [{ total: 1, used: 1, slug, state: 'corrupt', created_at: date, expires_at: date, extended_count: 0, lead_id: null, cleanup: 'pending' }]
  expect(await call()).toMatchObject({ status: 503, body: { code: 'demo_unavailable' } })
})
it('requires step-up for stop, with no write or audit when stale', async () => {
  fresh = false
  expect(await stop()).toMatchObject({ status: 403, body: { code: 'step_up_required' } })
  expect(statements.some(row => row.sql.includes('demo_sessions') || row.sql.startsWith('INSERT INTO audit_events'))).toBe(false)
})
it('ends once, wipes entry handoffs, preserves cooldown, and audits the trusted numeric account identity and reason', async () => {
  expect(await stop()).toMatchObject({ status: 200, body: { slug, outcome: 'dropped' } })
  expect(statements.find(row => row.sql.startsWith('UPDATE demo_handoffs'))?.params).toEqual([sessionId, 'expired'])
  const audit = statements.find(row => row.sql.startsWith('INSERT INTO audit_events'))
  expect(audit?.params.slice(1, 5)).toEqual(['account:7', 'demo.dropped', slug, 'Abusive bulk upload'])
  expect(await stop()).toMatchObject({ status: 200, body: { slug, outcome: 'already_ended' } })
  expect(statements.filter(row => row.sql.startsWith('INSERT INTO audit_events'))).toHaveLength(1)
  expect(statements.some(row => row.sql.includes('UPDATE demo_claims'))).toBe(false)
})
it('rechecks a revoked role inside the write transaction before touching the demo', async () => {
  revokeBeforeWrite = true
  expect((await stop()).status).toBe(403)
  expect(statements.some(row => row.sql.includes('demo_sessions'))).toBe(false)
})
it.each([{ confirm_slug: 'demo-aaaaaaaaaaaa' }, { reason: ' ' }, { clear_cooldown: true }, { operator: 'account:1' }])('refuses an invalid stop %j before the mutation', async input => {
  expect((await stop(input)).status).toBe(422)
  expect(statements.some(row => row.sql.includes('demo_sessions'))).toBe(false)
})
it.each(['page=0', 'page=10001', 'page=1&page=2', 'page=1e2', 'visitor=foo'])('refuses unbounded or ambiguous listing query %s', async query => {
  expect((await call('GET', `/v1/demos?${query}`)).status).toBe(422)
})
it('offers no extension or cooldown commands and rejects wrong methods', async () => {
  expect((await call('POST')).status).toBe(404)
  expect((await call('GET', `/v1/demos/${slug}/drop`)).status).toBe(404)
  expect((await call('POST', `/v1/demos/${slug}/extend`, {})).status).toBe(404)
})
