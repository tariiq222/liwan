import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { url } from './commercial-helpers.js'
import { migrateBelow } from './helpers/migrations.js'

const suite = url ? describe : describe.skip
const FOUNDING_VERSION = 108
const DIGEST = 'a'.repeat(64)

suite('schema_108 prepares founding on a database that ran schema_001..107', () => {
  const dbName = `liwan_control_scratch_founding${randomUUID().slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false
  const tenant = async () => {
    const id = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'T','saas','shared_managed',$2,false)", [id, `target-${id}`])
    return id
  }
  /** One onboarding row; `founding` and `sha256` are left out of the insert when undefined. */
  const onboarding = async (stage: string, founding?: unknown, sha256?: string | null) => {
    const id = randomUUID(), name = `t${id.replaceAll('-', '')}`
    await pool.query("INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,stage) VALUES($1,$2,'issuer',1,$3,'A','a@example.test',$4,$4,$4,$5)",
      [id, await tenant(), DIGEST, name, stage])
    if (founding !== undefined || sha256 !== undefined) await pool.query('UPDATE shared_onboardings SET founding=$2,founding_sha256=$3 WHERE request_id=$1', [id, founding === undefined ? null : JSON.stringify(founding), sha256 ?? null])
    return id
  }
  const subscription = (id: number, columns: Record<string, unknown> = {}) => {
    const row = { subscription_id: id, revision: 1, snapshot: JSON.stringify({ status: 'founding' }), origin: 'pull', ...columns }
    return pool.query(`INSERT INTO billing_source_subscriptions(${Object.keys(row).join(',')}) VALUES(${Object.keys(row).map((_, i) => `$${i + 1}`).join(',')})`, Object.values(row))
  }

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName), max: 4 })
    await migrateBelow(pool, FOUNDING_VERSION)
    await subscription(1)
    await subscription(2, { hold: 'unbound', held_since: new Date() })
    await subscription(3, { control_tenant_id: await tenant(), bound_at: new Date() })
    for (const stage of ['reserved', 'needs_intervention', 'active']) await onboarding(stage)
    await migrate(pool)
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })

  it('leaves every stored subscription to the team, and every onboarding without a payload', async () => {
    expect((await pool.query('SELECT subscription_id::int AS id,founding_mode,erased_at FROM billing_source_subscriptions ORDER BY 1')).rows)
      .toEqual([1, 2, 3].map(id => ({ id, founding_mode: 'by_hand', erased_at: null })))
    expect((await pool.query('SELECT DISTINCT founding,founding_sha256 FROM shared_onboardings')).rows).toEqual([{ founding: null, founding_sha256: null }])
    expect((await pool.query('SELECT founding_enabled_since FROM control_plane_state')).rows).toEqual([{ founding_enabled_since: null }])
  })

  it('founds nothing for a writer that forgets the mode, and knows three modes', async () => {
    await subscription(10)
    expect((await pool.query('SELECT founding_mode FROM billing_source_subscriptions WHERE subscription_id=10')).rows[0].founding_mode).toBe('by_hand')
    for (const [id, mode] of [[11, 'auto'], [12, 'confirmed']] as const) await subscription(id, { founding_mode: mode })
    await expect(subscription(13, { founding_mode: 'other' })).rejects.toThrow(/founding_mode_check/)
    await expect(subscription(13, { founding_mode: null })).rejects.toThrow(/not-null/)
  })

  it('refuses an activation that keeps the payload, and accepts the one that clears it in the same update', async () => {
    const id = await onboarding('activating', { supportAccount: {} }, DIGEST)
    await expect(pool.query("UPDATE shared_onboardings SET stage='active' WHERE request_id=$1", [id])).rejects.toThrow(/shared_onboardings_founding_kept/)
    await pool.query("UPDATE shared_onboardings SET stage='active',founding=NULL WHERE request_id=$1", [id])
    expect((await pool.query('SELECT stage,founding,founding_sha256 FROM shared_onboardings WHERE request_id=$1', [id])).rows[0]).toEqual({ stage: 'active', founding: null, founding_sha256: DIGEST })
  })

  it('refuses to clear the payload before the workspace is active, and to store one half of the pair', async () => {
    for (const stage of ['reserved', 'queued', 'verifying', 'activating', 'needs_intervention']) {
      const id = await onboarding(stage, { supportAccount: {} }, DIGEST)
      await expect(pool.query('UPDATE shared_onboardings SET founding=NULL WHERE request_id=$1', [id]), stage).rejects.toThrow(/shared_onboardings_founding_kept/)
      // the erasure of a deleted workspace takes both
      await pool.query('UPDATE shared_onboardings SET founding=NULL,founding_sha256=NULL WHERE request_id=$1', [id])
    }
    await expect(onboarding('reserved', { supportAccount: {} }, null)).rejects.toThrow(/shared_onboardings_founding_kept/)
    await expect(onboarding('reserved', [], DIGEST)).rejects.toThrow(/founding_check/)
    await expect(onboarding('reserved', {}, 'A'.repeat(64))).rejects.toThrow(/founding_sha256_check/)
  })

  it('accepts the holds and issue kinds of before and the new ones, and no other', async () => {
    const holds = ['unbound', 'other_source', 'unmapped_code', 'compile_refused', 'awaiting_pull', 'awaiting_status_push', 'delivery_in_flight', 'delivery_failed', 'tenant_unavailable',
      'founding', 'founding_held', 'founding_failed']
    for (const [index, hold] of holds.entries()) await subscription(100 + index, { hold, held_since: new Date() })
    await expect(subscription(200, { hold: 'other', held_since: new Date() })).rejects.toThrow(/hold_check/)
    const kinds = ['unmapped_code', 'subscription_held', 'pull_failing', 'pull_item_invalid', 'writeback_failing', 'credit_held', 'credit_refused', 'revision_conflict', 'revision_regressed',
      'ended_reopen_refused', 'activation_lapsed', 'delivery_failed', 'coverage_unknown', 'event_gap', 'invoice_conflict', 'founding_held', 'founding_failed', 'founding_skipped', 'founding_changed']
    const issue = (kind: string) => pool.query("INSERT INTO billing_source_issues(id,kind,subject) VALUES($1,$2,'subscription:1')", [randomUUID(), kind])
    for (const kind of kinds) await issue(kind)
    await expect(issue('other')).rejects.toThrow(/kind_check/)
  })

  it('lets the runtime role read and write the new columns through its table grants', async () => {
    for (const [table, column] of [['billing_source_subscriptions', 'founding_mode'], ['billing_source_subscriptions', 'erased_at'], ['shared_onboardings', 'founding'],
      ['shared_onboardings', 'founding_sha256'], ['control_plane_state', 'founding_enabled_since']]) {
      expect((await pool.query("SELECT has_column_privilege('liwan_control_app',$1,$2,'SELECT') AND has_column_privilege('liwan_control_app',$1,$2,'UPDATE') AS granted", [table, column])).rows[0].granted, column).toBe(true)
    }
  })
})
