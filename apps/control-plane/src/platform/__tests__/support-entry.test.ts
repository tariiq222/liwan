import { generateKeyPairSync, randomUUID, verify } from 'node:crypto'
import type { Pool } from 'pg'
import { describe, expect, it } from 'vitest'
import { platformConfig } from '../config.js'
import { platformHttp } from '../http.js'
import { config, identityOf, signed } from './helpers.js'

const pair = generateKeyPairSync('ed25519')
const seed = pair.privateKey.export({ format: 'jwk' }).d!
const configured = () => platformConfig({ PLATFORM_SERVICE_ISSUER: config.issuer, PLATFORM_SERVICE_KEY: config.key, SUPPORT_ENTRY_SIGNING_KEY: seed, SUPPORT_ENTRY_SIGNING_KEY_ID: 'support-current' })!
const workspace = randomUUID(), supportGrant = randomUUID(), readGrant = randomUUID()
const staff = 'a'.repeat(64)
const issueInput = { employee_name: 'موظف الدعم', reason: 'Investigate the customer request', staff_grant: staff }
const path = (operation: string, id: string = workspace) => `/v1/platform/workspaces/${id}/support/${operation}`

/** External PostgreSQL boundary only. SQL predicates are covered separately by native PG tests. */
function fixture() {
  const flags = { support: supportGrant as string | null, read: readGrant as string | null, enabled: true, retired: false, status: 'active', commercial_mode: 'saas', hosting_model: 'shared_managed', maintenance: false, deletion: false, demo: false, blocked: false, host: 'customer.example.test', database: 'liwan_scratch_support', revision: 1, restored_at: null as Date | null, now: new Date(), failAudit: false }
  const entries: { id: string; actor: string; action: string; subject: string; reason: string; metadata: any; created_at: Date }[] = []
  const sql: string[] = []
  const query = async (text: string, values: any[] = []) => {
    sql.push(text)
    const result = (rows: any[]) => ({ rows, rowCount: rows.length })
    if (/^(BEGIN|COMMIT|ROLLBACK)/.test(text) || text.includes('pg_advisory') || text.startsWith('SET LOCAL')) return result([])
    if (text.includes('service_nonces')) return result([{}])
    if (text.includes('FROM platform_actors')) {
      const id = values[3] === 'workspaces.support.enter' ? flags.support : flags.read
      return result(id ? [{ id, issuer: values[0], subject: values[1], user_id: values[2], capability: values[3] }] : [])
    }
    if (text.includes('INSERT INTO platform_audit_events')) return result([])
    if (text.startsWith('SELECT 1 FROM tenants') || text.startsWith('SELECT 1 FROM shared_registry_bindings')) return result([{}])
    if (text.includes('SELECT id FROM customers')) return result([])
    if (text.includes('FROM tenants t')) return result([{ ...flags, host: flags.host, database_name: flags.database, tenant_id: 'customer_workspace', filestore: flags.database, registry_revision: flags.revision, operations_enabled: true, maintenance_open: flags.maintenance, deletion_open: flags.deletion, demo: flags.demo, restore_open: flags.blocked }])
    if (text.includes('FROM control_plane_state')) return result([{ restored_at: flags.restored_at, now: flags.now }])
    if (text.includes('INSERT INTO audit_events')) {
      if (flags.failAudit) throw Error('audit unavailable')
      entries.push({ id: values[0], actor: values[1], action: values[2], subject: values[3], reason: values[4], metadata: typeof values[5] === 'string' ? JSON.parse(values[5]) : values[5], created_at: flags.now })
      return result([])
    }
    if (text.includes('FROM audit_events')) return result(entries.filter(entry => entry.id === values[0]))
    throw Error(`Unexpected SQL ${text}`)
  }
  const client = { query, release() {} }
  return { pool: { query, connect: async () => client } as unknown as Pool, flags, entries, sql }
}
const request = (pool: Pool, operation: string, input: Record<string, unknown>, options: { actor?: number; subject?: string; workspace?: string; configuration?: ReturnType<typeof configured> } = {}) => platformHttp(pool, options.configuration ?? configured(), signed({ path: path(operation, options.workspace), actor: options.actor ?? 7, subject: options.subject, input }))
const issued = async (f: ReturnType<typeof fixture>) => {
  const response = await request(f.pool, 'issue', issueInput)
  expect(response?.status, JSON.stringify(f.sql)).toBe(200)
  return response!.data as { token: string; entry_id: string; grant_id: string; expires_at: number }
}
const checkInput = (entry: { entry_id: string; grant_id: string }) => ({ entry_id: entry.entry_id, grant_id: entry.grant_id, staff_grant: staff })

describe('support signer platform configuration', () => {
  it('refuses partial configuration even when the platform service is off', () => {
    for (const env of [{ SUPPORT_ENTRY_SIGNING_KEY: seed }, { SUPPORT_ENTRY_SIGNING_KEY_ID: 'support-current' }]) expect(() => platformConfig(env)).toThrow(/SUPPORT_ENTRY_SIGNING/)
  })
  it('accepts a separate generated key and refuses malformed and reserved test credentials without disclosing them', () => {
    expect(configured().supportEntrySigner).toBeTypeOf('function')
    for (const [key, id] of [[seed, 'test-deployment'], ['bad-secret-value', 'support-current'], ['V9YoU4O5pn2N_BJmgCAxnnmTHit1U4cuKqLD5B1qwYs', 'support-current']]) {
      const attempt = () => platformConfig({ PLATFORM_SERVICE_ISSUER: config.issuer, PLATFORM_SERVICE_KEY: config.key, SUPPORT_ENTRY_SIGNING_KEY: key, SUPPORT_ENTRY_SIGNING_KEY_ID: id })
      expect(attempt).toThrow(/SUPPORT_ENTRY_SIGNING/)
      expect(attempt).not.toThrow(key!)
    }
  })
})

describe('signed platform support broker', () => {
  it('issues a server-generated signed entry and stores immutable authority and target without its bearer', async () => {
    const f = fixture(), answer = await issued(f)
    expect(answer).toMatchObject({ grant_id: supportGrant, workspace_id: workspace, host: f.flags.host, database: f.flags.database, expires_at: Math.floor(f.flags.now.getTime() / 1000) + 60 })
    const [kid, payload, signature] = answer.token.split('.')
    expect(kid).toBe('support-current')
    expect(verify(null, Buffer.from(`liwan-support-entry\n${kid}.${payload}`), pair.publicKey, Buffer.from(signature!, 'base64url'))).toBe(true)
    expect(JSON.parse(Buffer.from(payload!, 'base64url').toString())).toMatchObject({ entry_id: answer.entry_id, workspace_id: workspace, employee: { id: 7, name: issueInput.employee_name } })
    expect(JSON.stringify(f.entries)).not.toContain(answer.token)
    expect(f.entries).toHaveLength(1)
    expect(f.entries[0]).toMatchObject({ action: 'support_entry.issued', reason: issueInput.reason, metadata: { workspace_id: workspace, issuer: config.issuer, subject: identityOf(7).subject, grant_id: supportGrant, read_grant_id: readGrant, staff_grant: staff, employee_name: issueInput.employee_name } })
    expect((await request(f.pool, 'check', checkInput(answer)))?.data).toEqual({ entry_id: answer.entry_id, workspace_id: workspace, host: f.flags.host, database: f.flags.database, grant_id: supportGrant })
  })
  it('requires a configured signer, both capabilities and strict trusted input', async () => {
    const f = fixture()
    expect((await request(f.pool, 'issue', issueInput, { configuration: config }))?.status).toBe(503)
    for (const key of ['support', 'read'] as const) { const saved = f.flags[key]; f.flags[key] = null; expect((await request(f.pool, 'issue', issueInput))?.status).toBe(403); f.flags[key] = saved }
    for (const input of [{ ...issueInput, actor: 8 }, { ...issueInput, host: 'other.test' }, { ...issueInput, reason: '' }, { ...issueInput, reason: 'Reason\u0000bad' }, { ...issueInput, reason: 'Reason\u0085bad' }, { ...issueInput, staff_grant: 'A'.repeat(64) }, { ...issueInput, employee_name: '\u202eBad' }]) expect((await request(f.pool, 'issue', input))?.status).toBe(422)
    expect(f.entries).toHaveLength(0)
  })
  it.each(['support', 'read'] as const)('does not revive an issued entry after %s revoke and regrant', async capability => {
    const f = fixture(), answer = await issued(f)
    f.flags[capability] = null
    expect((await request(f.pool, 'check', checkInput(answer)))?.status).toBe(403)
    f.flags[capability] = randomUUID()
    expect((await request(f.pool, 'check', checkInput(answer)))?.status).toBe(403)
  })
  it('refuses another identity, source grant, workspace, target revision, restored copy and expired visit', async () => {
    const f = fixture(), answer = await issued(f), input = checkInput(answer)
    for (const options of [{ actor: 8 }, { subject: randomUUID() }, { workspace: randomUUID() }]) expect((await request(f.pool, 'check', input, options))?.status).toBe(403)
    expect((await request(f.pool, 'check', { ...input, staff_grant: 'b'.repeat(64) }))?.status).toBe(403)
    expect((await request(f.pool, 'check', { ...input, grant_id: randomUUID() }))?.status).toBe(403)
    f.flags.revision++
    expect((await request(f.pool, 'check', input))?.status).toBe(403)
    f.flags.revision--
    f.flags.restored_at = new Date(f.flags.now.getTime() + 1)
    expect((await request(f.pool, 'check', input))?.status).toBe(403)
    f.flags.restored_at = null
    f.flags.now = new Date(f.flags.now.getTime() + 1860_000)
    expect((await request(f.pool, 'check', input))?.status).toBe(403)
  })
  it.each([{ enabled: false }, { retired: true }, { status: 'suspended' }, { commercial_mode: 'non_saas' }, { hosting_model: 'managed_dedicated' }, { maintenance: true }, { deletion: true }, { demo: true }, { blocked: true }])('refuses issuance and checking for unavailable target %j', async change => {
    const f = fixture(), answer = await issued(f)
    Object.assign(f.flags, change)
    expect((await request(f.pool, 'issue', issueInput))?.status).toBe(403)
    expect((await request(f.pool, 'check', checkInput(answer)))?.status).toBe(403)
    expect(f.entries).toHaveLength(1)
  })
  it('returns no token when the issuance audit cannot persist', async () => {
    const f = fixture(); f.flags.failAudit = true
    expect((await request(f.pool, 'issue', issueInput))?.status).toBe(503)
  })
})
