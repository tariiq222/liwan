import { generateKeyPairSync, randomBytes, randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { migrate } from '../../db.js'
import { url } from '../../__tests__/commercial-helpers.js'
import { grantPlatformActor, revokePlatformActor } from '../actors.js'
import { platformConfig } from '../config.js'
import { platformHttp } from '../http.js'
import { config, freshUser, identityOf, signed } from './helpers.js'

/** Native PostgreSQL acceptance. The coordinator supplies an isolated CP database; no runner/provider is invoked. */
describe.skipIf(!url)('support entry authority against PostgreSQL', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  const privateSeed = generateKeyPairSync('ed25519').privateKey.export({ format: 'jwk' }).d!
  const platform = platformConfig({ PLATFORM_SERVICE_ISSUER: config.issuer, PLATFORM_SERVICE_KEY: config.key, SUPPORT_ENTRY_SIGNING_KEY: privateSeed, SUPPORT_ENTRY_SIGNING_KEY_ID: 'support-native' })!
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  async function setup() {
    const workspace = randomUUID(), actor = freshUser(), tenant = `support_${workspace.replaceAll('-', '').slice(0, 20)}`
    const host = `${tenant.replaceAll('_', '-')}.example.test`, database = `liwan_scratch_${tenant}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,post_trial_supported,excess_supported,status) VALUES($1,'Support acceptance','saas','shared_managed',$2,true,true,true,'active')", [workspace, tenant])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [workspace, tenant, host, database])
    for (const capability of ['workspaces.support.enter', 'workspaces.read'] as const) await grantPlatformActor(pool, { ...identityOf(actor), capability, by: 'test:owner', reason: 'Assigned support acceptance' })
    const staff = randomBytes(32).toString('hex')
    const input = { employee_name: 'Support Employee', reason: 'Investigate customer report', staff_grant: staff }
    const call = (operation: string, body: Record<string, unknown>, overrides: { actor?: number; subject?: string; workspace?: string } = {}) => platformHttp(pool, platform, signed({ path: `/v1/platform/workspaces/${overrides.workspace ?? workspace}/support/${operation}`, actor: overrides.actor ?? actor, subject: overrides.subject, input: body }))
    const issue = async () => {
      const answer = await call('issue', input)
      expect(answer?.status).toBe(200)
      return answer!.data as { entry_id: string; grant_id: string; token: string; expires_at: number }
    }
    const check = (entry: { entry_id: string; grant_id: string }, overrides: Record<string, unknown> = {}) => call('check', { entry_id: entry.entry_id, grant_id: entry.grant_id, staff_grant: staff, ...overrides })
    return { workspace, actor, host, database, staff, input, call, issue, check }
  }

  it('persists original identity, source grant, binding and reason without storing a bearer', async () => {
    const f = await setup(), entry = await f.issue()
    const row = (await pool.query('SELECT * FROM audit_events WHERE id=$1', [entry.entry_id])).rows[0]
    expect(row).toMatchObject({ action: 'support_entry.issued', subject: f.workspace, reason: f.input.reason,
      metadata: { workspace_id: f.workspace, issuer: config.issuer, subject: identityOf(f.actor).subject, user_id: f.actor, grant_id: entry.grant_id, staff_grant: f.staff, employee_name: f.input.employee_name, binding: { host: f.host, database: f.database }, expires_at: entry.expires_at } })
    expect(JSON.stringify(row)).not.toContain(entry.token)
    expect((await f.check(entry))?.data).toEqual({ entry_id: entry.entry_id, workspace_id: f.workspace, host: f.host, database: f.database, grant_id: entry.grant_id })
    const later = await f.issue()
    expect(later.entry_id).not.toBe(entry.entry_id)
  })

  it.each(['workspaces.support.enter', 'workspaces.read'] as const)('refuses revoked and regranted original %s authority', async capability => {
    const f = await setup(), entry = await f.issue()
    const change = { ...identityOf(f.actor), capability, by: 'test:owner', reason: 'End support assignment' }
    await revokePlatformActor(pool, change)
    expect((await f.check(entry))?.status).toBe(403)
    await grantPlatformActor(pool, { ...change, reason: 'Start new support assignment' })
    expect((await f.check(entry))?.status).toBe(403)
  })

  it('rechecks grants after waiting on the durable original grant-row lock', async () => {
    const f = await setup(), entry = await f.issue(), client = await pool.connect()
    let pending: ReturnType<typeof platformHttp> | undefined
    let lockTimer: ReturnType<typeof setTimeout> | undefined
    let reachedLock!: () => void
    const lockAttempted = new Promise<void>(resolve => { reachedLock = resolve })
    const observedPool = {
      query: pool.query.bind(pool),
      connect: async () => {
        const connection = await pool.connect()
        // A missed observation must not leave a native query waiting beyond this test.
        await connection.query("SET statement_timeout = '2500ms'")
        return { query: (text: string, values?: unknown[]) => {
          if (text.includes('FROM platform_actors') && text.includes('FOR SHARE')) reachedLock()
          return connection.query(text, values)
        }, release: () => connection.release(true) }
      },
    } as unknown as Pool
    try {
      await client.query('BEGIN')
      // Permit preflight audit's FK KEY SHARE while blocking the authority's FOR SHARE.
      await client.query('SELECT 1 FROM platform_actors WHERE id=$1 FOR NO KEY UPDATE', [entry.grant_id])
      pending = platformHttp(observedPool, platform, signed({ path: `/v1/platform/workspaces/${f.workspace}/support/check`, actor: f.actor,
        input: { entry_id: entry.entry_id, grant_id: entry.grant_id, staff_grant: f.staff } }))
      const failedRequest = pending.then(() => { throw new Error('Support check ended before reaching the authority lock') })
      await Promise.race([
        lockAttempted, failedRequest,
        new Promise<never>((_, reject) => { lockTimer = setTimeout(() => reject(new Error('Support check never reached the authority lock')), 1500) }),
      ])
      // The request passed preflight, and now waits for the original grant row.
      await client.query("UPDATE platform_actors SET revoked_at=clock_timestamp(),revoked_by='test:owner',revoke_reason='End support visit' WHERE id=$1", [entry.grant_id])
      await client.query('COMMIT')
      expect((await pending)?.status).toBe(403)
    } finally {
      clearTimeout(lockTimer)
      try { await client.query('ROLLBACK') } finally { client.release() }
      // Release the blocker before joining the request, even when observation failed.
      await pending?.catch(() => undefined)
    }
  })

  it('refuses subject reuse, another workspace and source-grant substitution', async () => {
    const f = await setup(), foreign = await setup(), entry = await f.issue()
    const body = { entry_id: entry.entry_id, grant_id: entry.grant_id, staff_grant: f.staff }
    expect((await f.call('check', body, { actor: foreign.actor }))?.status).toBe(403)
    expect((await f.call('check', body, { subject: randomUUID() }))?.status).toBe(403)
    expect((await f.call('check', body, { workspace: foreign.workspace }))?.status).toBe(403)
    expect((await f.check(entry, { staff_grant: randomBytes(32).toString('hex') }))?.status).toBe(403)
  })

  it('refuses target switches, disabled routes, inactive tenants and maintenance', async () => {
    const f = await setup(), entry = await f.issue()
    await pool.query('UPDATE shared_registry_bindings SET host=$2,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [f.workspace, `other-${randomUUID()}.example.test`])
    expect((await f.check(entry))?.status).toBe(403)
    await pool.query('UPDATE shared_registry_bindings SET host=$2,registry_revision=registry_revision+1,enabled=false WHERE control_tenant_id=$1', [f.workspace, f.host])
    expect((await f.call('issue', f.input))?.status).toBe(403)
    await pool.query('UPDATE shared_registry_bindings SET enabled=true,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [f.workspace])
    const currentEntry = await f.issue()
    await pool.query("UPDATE tenants SET status='registered' WHERE id=$1", [f.workspace])
    expect((await f.check(currentEntry))?.status).toBe(403)
    await pool.query("UPDATE tenants SET status='active' WHERE id=$1", [f.workspace])
    await pool.query("INSERT INTO workspace_maintenance(control_tenant_id,operator,reason) VALUES($1,'test:owner','Restore workspace database')", [f.workspace])
    expect((await f.check(currentEntry))?.status).toBe(403)
    expect((await f.call('issue', f.input))?.status).toBe(403)
  })

  it('refuses missing issuance, expired visits and an issuance from before CP restore', async () => {
    const f = await setup(), entry = await f.issue()
    expect((await f.check({ ...entry, entry_id: randomUUID() }))?.status).toBe(403)
    await pool.query("UPDATE audit_events SET metadata=jsonb_set(metadata,'{issued_at}',to_jsonb(floor(extract(epoch FROM clock_timestamp()))::bigint-1860)) WHERE id=$1", [entry.entry_id])
    expect((await f.check(entry))?.status).toBe(403)
    const newEntry = await f.issue()
    const previous = (await pool.query('SELECT restored_at FROM control_plane_state WHERE singleton=true')).rows[0].restored_at
    try {
      await pool.query('UPDATE control_plane_state SET restored_at=clock_timestamp() WHERE singleton=true')
      expect((await f.check(newEntry))?.status).toBe(403)
    } finally { await pool.query('UPDATE control_plane_state SET restored_at=$1 WHERE singleton=true', [previous]) }
  })
})
