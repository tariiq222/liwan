import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createHash, randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { Pool, type PoolClient } from 'pg'
import { lockRevisionParent, nextVersion } from '../commercial/lifecycle.js'
import { PLAN_KIND } from '../commercial/plans.js'
import { loadMigrations, migrate, transaction } from '../db.js'
import { loadSignupOffer } from '../signup/offer.js'
import { client, url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
const PLAN = '00000000-0000-4000-8000-0000000000b1'

suite('seed trial migration', () => {
  const dbName = `liwan_control_scratch_seedtrial${randomUUID().slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName) })
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })
  beforeEach(async () => {
    await pool.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public')
  })

  async function migrateThrough83() {
    const c = await pool.connect()
    try {
      await c.query('BEGIN')
      await c.query('CREATE TABLE schema_migrations(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
      for (const [version, body] of await loadMigrations()) {
        if (version > 83) break
        await c.query(body)
        await c.query('INSERT INTO schema_migrations(version) VALUES($1)', [version])
      }
      await c.query('COMMIT')
    } catch (error) { await c.query('ROLLBACK'); throw error } finally { c.release() }
  }
  const revisions = async () => (await pool.query('SELECT * FROM plan_revisions WHERE plan_id=$1 ORDER BY version', [PLAN])).rows
  const current = async () => (await pool.query("SELECT * FROM plan_revisions WHERE plan_id=$1 AND status='published' AND available ORDER BY version DESC LIMIT 1", [PLAN])).rows[0]

  it('fresh migrations seed a 14-day trial and signup offer once a catalog exists', async () => {
    await migrate(pool)
    const plan = await current()
    expect(plan.trial_days).toBe(14)
    const version = `seed-trial-${randomUUID()}`
    const raw = await readFile(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url))
    await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)",
      [randomUUID(), version, JSON.parse(raw.toString()), createHash('sha256').update(raw).digest('hex')])
    const release = await client(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Seed trial acceptance' })
    expect(release.status).toBe(201)
    const offer = await loadSignupOffer(pool, PLAN)
    expect(offer.offer.trial_days).toBe(14)
    expect(offer.offer.offer_revision).toBe(plan.id)
  })

  it('supersedes the zero-trial revision from 083 without changing its content', async () => {
    await migrateThrough83()
    const old = await current()
    expect(old.trial_days).toBe(0)
    const before = await revisions()
    const customerId = randomUUID(), subscriptionId = randomUUID(), subscriptionRevisionId = randomUUID()
    await pool.query("INSERT INTO customers(id,name) VALUES($1,'Existing subscriber')", [customerId])
    await pool.query("INSERT INTO subscriptions(id,customer_id,state) VALUES($1,$2,'active')", [subscriptionId, customerId])
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)',
      [subscriptionRevisionId, subscriptionId, { plan_revision_id: old.id }, randomUUID()])
    await pool.query('UPDATE subscriptions SET applied_revision_id=$2, revision=revision+1 WHERE id=$1', [subscriptionId, subscriptionRevisionId])
    const subscriber = (await pool.query('SELECT * FROM subscriptions WHERE id=$1', [subscriptionId])).rows[0]
    await migrate(pool)
    expect((await pool.query('SELECT * FROM subscriptions WHERE id=$1', [subscriptionId])).rows[0]).toEqual(subscriber)
    expect((await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [subscriptionRevisionId])).rows[0].snapshot.plan_revision_id).toBe(old.id)
    const after = await revisions()
    const next = await current()
    expect(after).toHaveLength(before.length + 1)
    expect(next.version).toBe(Math.max(...before.map(r => r.version)) + 1)
    expect(next.trial_days).toBe(14)
    expect(after.find(r => r.id === old.id).available).toBe(false)
    for (const key of ['name', 'audience', 'audience_customer_id', 'term_months', 'currency', 'prices', 'platform_limits', 'included_bundle_revision_ids', 'optional_bundle_revision_ids', 'included_extra_branches', 'extra_branch_prices', 'extra_branches_limit', 'included_users', 'included_storage_mb', 'storage_step_mb', 'storage_step_threshold_mb', 'storage_large_step_mb', 'user_prices', 'storage_prices', 'policy_revision_id', 'grace_days', 'auto_suspend', 'auto_renew_allowed']) {
      expect(next[key], key).toEqual(old[key])
    }
    const digest = createHash('sha256').update(`liwan-seed-trial-14:${old.id}`).digest('hex')
    expect(next.content_digest).toBe(digest)
    expect(next.validated_digest).toBe(digest)
    expect((await pool.query('SELECT next_version FROM commercial_plans WHERE id=$1', [PLAN])).rows[0].next_version).toBeGreaterThan(next.version)
    await migrate(pool)
    expect(await revisions()).toEqual(after)
  })

  it('does nothing when any published revision of the seed plan already carries a trial', async () => {
    const insertRevision = async (fromId: string, trialDays: number, available: boolean) => {
      await pool.query(`INSERT INTO plan_revisions(id,plan_id,version,name,audience,audience_customer_id,status,available,term_months,currency,
        prices,platform_limits,included_bundle_revision_ids,optional_bundle_revision_ids,included_extra_branches,extra_branch_prices,extra_branches_limit,
        included_users,included_storage_mb,storage_step_mb,storage_step_threshold_mb,storage_large_step_mb,user_prices,storage_prices,
        policy_revision_id,trial_days,grace_days,auto_suspend,auto_renew_allowed,content_digest,validated_digest,published_at)
        SELECT $2,plan_id,(SELECT max(version) FROM plan_revisions WHERE plan_id=plan_id)+1,name,audience,audience_customer_id,'published',$4,term_months,currency,
        prices,platform_limits,included_bundle_revision_ids,optional_bundle_revision_ids,included_extra_branches,extra_branch_prices,extra_branches_limit,
        included_users,included_storage_mb,storage_step_mb,storage_step_threshold_mb,storage_large_step_mb,user_prices,storage_prices,
        policy_revision_id,$3,grace_days,auto_suspend,auto_renew_allowed,'preexisting','preexisting',now() FROM plan_revisions WHERE id=$1`,
        [fromId, randomUUID(), trialDays, available])
    }
    for (const earlierAvailable of [false, true]) {
      await pool.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public')
      await migrateThrough83()
      const seed = await current()
      expect(seed.trial_days).toBe(0)
      // An operator already managed the trial on purpose: a published revision carries 30 days, then a later one
      // becomes the current revision without a trial.
      await pool.query('UPDATE plan_revisions SET available=false, edit_revision=edit_revision+1 WHERE id=$1', [seed.id])
      await insertRevision(seed.id, 30, earlierAvailable)
      await insertRevision(seed.id, 0, true)
      expect((await current()).trial_days).toBe(0)
      const before = await revisions()
      const planBefore = (await pool.query('SELECT * FROM commercial_plans WHERE id=$1', [PLAN])).rows[0]
      await migrate(pool)
      expect(await revisions()).toEqual(before)
      expect((await current()).trial_days).toBe(0)
      expect((await pool.query('SELECT * FROM commercial_plans WHERE id=$1', [PLAN])).rows[0]).toEqual(planBefore)
    }
  })

  it('allocates the superseding revision from the plan next_version, never reusing a deleted draft version', async () => {
    await migrateThrough83()
    // An operator took the next version as a draft and deleted it: only v1 is published and next_version is 3.
    await pool.query('UPDATE commercial_plans SET next_version=next_version+1 WHERE id=$1', [PLAN])
    const seed = await current()
    const draftId = randomUUID()
    await pool.query(`INSERT INTO plan_revisions(id,plan_id,version,name,audience,audience_customer_id,status,available,term_months,currency,
      prices,platform_limits,included_bundle_revision_ids,optional_bundle_revision_ids,included_extra_branches,extra_branch_prices,extra_branches_limit,
      included_users,included_storage_mb,storage_step_mb,storage_step_threshold_mb,storage_large_step_mb,user_prices,storage_prices,
      policy_revision_id,trial_days,grace_days,auto_suspend,auto_renew_allowed,content_digest,validated_digest,published_at)
      SELECT $2,plan_id,2,name,audience,audience_customer_id,'draft',false,term_months,currency,
      prices,platform_limits,included_bundle_revision_ids,optional_bundle_revision_ids,included_extra_branches,extra_branch_prices,extra_branches_limit,
      included_users,included_storage_mb,storage_step_mb,storage_step_threshold_mb,storage_large_step_mb,user_prices,storage_prices,
      policy_revision_id,trial_days,grace_days,auto_suspend,auto_renew_allowed,'draft','draft',now() FROM plan_revisions WHERE id=$1`,
      [seed.id, draftId])
    await pool.query('DELETE FROM plan_revisions WHERE id=$1', [draftId])
    expect((await current()).version).toBe(1)
    expect((await pool.query('SELECT next_version FROM commercial_plans WHERE id=$1', [PLAN])).rows[0].next_version).toBe(3)
    await migrate(pool)
    const published = await current()
    expect(published.version).toBe(3)
    expect((await pool.query('SELECT next_version FROM commercial_plans WHERE id=$1', [PLAN])).rows[0].next_version).toBe(4)
  })

  async function publishTrial(c: PoolClient, seedId: string, trialId: string) {
    await lockRevisionParent(c, PLAN_KIND, seedId)
    const version = await nextVersion(c, PLAN_KIND, PLAN)
    await c.query(`INSERT INTO plan_revisions(id,plan_id,version,name,audience,audience_customer_id,status,available,term_months,currency,
      prices,platform_limits,included_bundle_revision_ids,optional_bundle_revision_ids,included_extra_branches,extra_branch_prices,extra_branches_limit,
      included_users,included_storage_mb,storage_step_mb,storage_step_threshold_mb,storage_large_step_mb,user_prices,storage_prices,
      policy_revision_id,trial_days,grace_days,auto_suspend,auto_renew_allowed,content_digest,validated_digest,published_at)
      SELECT $2,plan_id,$3,name,audience,audience_customer_id,'published',true,term_months,currency,
      prices,platform_limits,included_bundle_revision_ids,optional_bundle_revision_ids,included_extra_branches,extra_branch_prices,extra_branches_limit,
      included_users,included_storage_mb,storage_step_mb,storage_step_threshold_mb,storage_large_step_mb,user_prices,storage_prices,
      policy_revision_id,30,grace_days,auto_suspend,auto_renew_allowed,'operator','operator',now() FROM plan_revisions WHERE id=$1`, [seedId, trialId, version])
    await c.query('UPDATE plan_revisions SET available=false, edit_revision=edit_revision+1 WHERE id=$1', [seedId])
  }

  it('does not change an operator-published revision with a trial', async () => {
    await migrateThrough83()
    const old = await current()
    await transaction(pool, c => publishTrial(c, old.id, randomUUID()))
    const before = await revisions()
    const planBefore = (await pool.query('SELECT * FROM commercial_plans WHERE id=$1', [PLAN])).rows[0]
    await migrate(pool)
    expect(await revisions()).toEqual(before)
    expect((await current()).trial_days).toBe(30)
    expect((await pool.query('SELECT * FROM commercial_plans WHERE id=$1', [PLAN])).rows[0]).toEqual(planBefore)
  })

  const waitForBlockedBy = (observer: PoolClient, blockerPid: number) => vi.waitFor(async () => {
    const { rows } = await observer.query<{ pid: number }>(`SELECT DISTINCT pid FROM pg_locks
      WHERE NOT granted AND $1 = ANY(pg_blocking_pids(pid))`, [blockerPid])
    expect(rows).toHaveLength(1)
    return rows[0]!.pid
  }, { timeout: 3_000 })

  it('keeps only the 30-day revision sellable when a publication holding the allocator lock commits during migration', async () => {
    await migrateThrough83()
    const seed = await current()
    const trialId = randomUUID()
    let migration: Promise<void> | undefined
    try {
      await transaction(pool, async publisher => {
        await publishTrial(publisher, seed.id, trialId)
        migration = migrate(pool)
        // Commit only once migrate() has reached the contended write or lock, not after an arbitrary delay.
        const { rows: [{ pid }] } = await publisher.query('SELECT pg_backend_pid() AS pid')
        await Promise.race([
          migration.then(() => { throw new Error('Migration did not wait for the publisher') }),
          waitForBlockedBy(publisher, pid),
        ])
      })
    } finally {
      await migration
    }
    const after = await revisions()
    expect(after.filter(r => r.status === 'published' && r.available).map(r => ({ id: r.id, trial_days: r.trial_days })))
      .toEqual([{ id: trialId, trial_days: 30 }])
    expect(after.map(r => r.trial_days)).toEqual([0, 30])
  })

  it('serializes draft allocation behind migration without deadlocking on the source revision', async () => {
    await migrateThrough83()
    const seed = await current()
    const allocate = (edit_revision: number) => client(pool)('POST', `/plans/${seed.id}/revisions`, { edit_revision, reason: 'Draft during seed trial migration' })
    // Stop the migration before it locks the source revision, not after the withdrawal has already locked it.
    await pool.query(`CREATE FUNCTION pause_seed_withdrawal() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN PERFORM pg_advisory_xact_lock(84001); RETURN NULL; END $$;
      CREATE TRIGGER pause_seed_withdrawal BEFORE UPDATE ON plan_revisions
      FOR EACH STATEMENT EXECUTE FUNCTION pause_seed_withdrawal()`)
    let migration: Promise<void> | undefined
    let draft: ReturnType<typeof allocate> | undefined
    try {
      await transaction(pool, async blocker => {
        await blocker.query('SELECT pg_advisory_xact_lock(84001)')
        const { rows: [{ pid }] } = await blocker.query('SELECT pg_backend_pid() AS pid')
        migration = migrate(pool)
        const migrationPid = await Promise.race([
          migration.then(() => { throw new Error('Migration did not reach the withdrawal barrier') }),
          waitForBlockedBy(blocker, pid),
        ])
        draft = allocate(seed.edit_revision)
        await Promise.race([
          draft.then(() => { throw new Error('Draft allocation did not wait for the migration') }),
          waitForBlockedBy(blocker, migrationPid),
        ])
      })
    } finally {
      await Promise.all([migration, draft])
    }
    expect(await draft).toMatchObject({ status: 409, body: { code: 'revision_conflict' } })
    expect(await allocate(seed.edit_revision + 1)).toMatchObject({ status: 201, body: { version: 3, status: 'draft' } })
    expect(await current()).toMatchObject({ version: 2, trial_days: 14 })
  })
})
