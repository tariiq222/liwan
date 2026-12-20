import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { readFile } from 'node:fs/promises'
import { Pool } from 'pg'
import { boxKeyId } from '../admin-auth/crypto.js'
import { openPaymentToken, openTokenDeletion, sealTokenDeletion } from '../commercial/payment-token.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { processTokenDeletions } from '../commercial/payment-token-deletion.js'
import { loadMigrations, lockSchemaMigrations, migrate } from '../db.js'
import { paymentTokenKeyring } from '../config.js'
import { resealAll } from '../reseal.js'
import { url } from './commercial-helpers.js'
import { seedQuotedSale } from './helpers/quoted-sale.js'

const suite = url ? describe : describe.skip
const SRC = new URL('../migrations/', import.meta.url)
/** schema_040 and schema_041 do not exist: the numbering skips them. */
const UP_TO_061 = Array.from({ length: 61 }, (_, i) => i + 1).filter(v => v !== 40 && v !== 41)
const fileFor = (version: number) => `schema_${String(version).padStart(3, '0')}.sql`

/** A database that ran schema_001..061 holds cards, form attempts and a declined order; schema_062, schema_063 and schema_064 must carry every one of them. */
suite('schema_062, schema_063 and schema_064 carry rows created under schema_058..061', () => {
  const dbName = `liwan_control_scratch_os${randomUUID().slice(0, 8).replace(/-/g, '')}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false
  const outboxIds = { legacy: '00000000-0000-4000-8000-000000000001', sealed: randomUUID(), stripped: randomUUID(), broken: 'ffffffff-ffff-4fff-bfff-ffffffffffff' }
  const adapter = new SimulatorAdapter({ env: { NODE_ENV: 'test' } })
  const ids = { customer: randomUUID(), subscription: randomUUID(), revision: randomUUID(), declined: randomUUID(), current: randomUUID(), olderInvoice: randomUUID(), paid: randomUUID(), invoice: randomUUID(), form: randomUUID(),
    activeCard: randomUUID(), removedCard: randomUUID(), clearedCard: 'ffffffff-ffff-4fff-bfff-ffffffffffff' }
  const metadata = { provider: adapter.provider, mode: adapter.mode, customer_id: ids.customer, card: { brand: 'visa', last_four: '4242' } }
  const outbox = async (id: string) => (await pool.query('SELECT payload,status,attempts,next_attempt_at FROM commercial_outbox WHERE id=$1', [id])).rows[0]
  const legacyDeletion = (id: string, payload: unknown) => pool.query(`INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload)
    VALUES($1,'payment_token.delete',$2,$1::uuid::text,$3)`, [id, ids.customer, JSON.stringify(payload)])
  let sealedBefore: Awaited<ReturnType<typeof outbox>>
  let strippedBefore: Awaited<ReturnType<typeof outbox>>

  const sale = (client: Pick<Pool, 'query'>) => seedQuotedSale(client, { customer: ids.customer, subscription: ids.subscription, total: 11500 })
  const order = async (client: Pick<Pool, 'query'>, id: string, state: string) => client.query(
    `INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent)
     VALUES($1,$2,$3,'new',$4,$5,$6,'not_started',$7,'fixture',11500,'SAR',2)`, [id, ids.customer, ids.subscription, (await sale(client)).quote, ids.revision, state, randomUUID()])
  const card = (client: { query: (sql: string, values: unknown[]) => Promise<unknown> }, id: string, token: string | null, status: string, isDefault: boolean) => client.query(
    `INSERT INTO payment_methods(id,customer_id,provider,mode,provider_token,brand,last_four,exp_month,exp_year,status,is_default,consent_at,consent_text_version,created_by,removed_at,removed_by)
     VALUES($1,$2,'moyasar','live',$3,'visa','4242',12,2030,$4,$5,now(),'v1','test',CASE WHEN $4='removed' THEN now() END,CASE WHEN $4='removed' THEN 'system' END)`, [id, ids.customer, token, status, isDefault])

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName), max: 4 })
    const migrations = await loadMigrations()
    const paymentVersion = [...migrations].find(([, sql]) => sql.includes('-- data-step: seal-payment-tokens'))![0]
    const client = await pool.connect()
    try {
      await client.query('CREATE TABLE IF NOT EXISTS schema_migrations(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
      for (const version of UP_TO_061) {
        await client.query(await readFile(new URL(fileFor(version), SRC), 'utf8'))
        await client.query('INSERT INTO schema_migrations(version) VALUES($1)', [version])
      }
      await client.query('INSERT INTO customers(id,name) VALUES($1,$2)', [ids.customer, 'Migration customer'])
      await client.query('INSERT INTO subscriptions(id,customer_id,auto_renew_enabled,auto_renew_consent_at) VALUES($1,$2,true,now())', [ids.subscription, ids.customer])
      const { quote, snapshot } = await sale(client)
      await client.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [ids.revision, ids.subscription, JSON.stringify(snapshot), quote])
      await order(client, ids.declined, 'failed')
      await client.query(`INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,due_at)
        VALUES($1,$2,$3,$4,'initial','issued','SAR',2,10000,1500,11500,'2026-01-01','2026-02-01',now())`, [ids.olderInvoice, ids.customer, ids.subscription, ids.declined])
      await order(client, ids.paid, 'paid')
      await client.query(`INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,due_at)
        VALUES($1,$2,$3,$4,'initial','paid','SAR',2,10000,1500,11500,'2026-01-01','2026-02-01',now())`, [ids.invoice, ids.customer, ids.subscription, ids.paid])
      await client.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,amount_minor,currency,exponent,status,kind,provider_intent_ref,save_card,consent_at,consent_text_version)
        VALUES($1,$2,$3,'moyasar','live',11500,'SAR',2,'pending','form','intent_061',true,now(),'v1')`, [ids.form, ids.paid, ids.invoice])
      await order(client, ids.current, 'failed')
      // Reproduce the real lock order: schema_062 holds ACCESS EXCLUSIVE on payment_methods, then
      // a later migration needs vendor_totp. A verifier must wait before taking any table locks.
      await client.query('BEGIN')
      let checking: ReturnType<typeof resealAll> | undefined
      try {
        await lockSchemaMigrations(client)
        await client.query(migrations.get(62)!)
        checking = resealAll(pool, { paymentTokens: paymentTokenKeyring(process.env) }, true)
        await vi.waitFor(async () => {
          const waiting = await client.query("SELECT 1 FROM pg_locks WHERE locktype='advisory' AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) AND classid=0 AND objid=1397969233 AND NOT granted")
          expect(waiting.rowCount).toBe(1)
        })
        await client.query('LOCK TABLE vendor_totp IN ACCESS EXCLUSIVE MODE NOWAIT')
      } finally {
        await client.query('ROLLBACK')
        await checking
      }
      for (const [version, sql] of migrations) {
        if (version <= 61 || version >= paymentVersion) continue
        await client.query(sql)
        await client.query('INSERT INTO schema_migrations(version) VALUES($1)', [version])
      }
      // With only a cleared row, an unguarded USING expression would succeed without processing any tokens.
      await card(client, ids.clearedCard, null, 'removed', false)
    } finally { client.release() }
    const pg = new URL(withDb(dbName))
    const constraints = async () => (await pool.query("SELECT conname,pg_get_constraintdef(oid) AS definition FROM pg_constraint WHERE conrelid='payment_methods'::regclass ORDER BY conname")).rows
    const before = await constraints()
    // Plain psql -f continues after a failed statement. Neither guarded block may commit any DDL.
    const directSql = (version: number) => {
      const result = spawnSync('psql', ['-X', '-w', '-f', fileURLToPath(new URL(fileFor(version), SRC))], {
        env: { PATH: process.env.PATH, PGHOST: pg.hostname, PGPORT: pg.port, PGDATABASE: dbName,
          PGUSER: decodeURIComponent(pg.username), PGPASSWORD: decodeURIComponent(pg.password) }, encoding: 'utf8', timeout: 5000,
      })
      if (result.error) throw result.error
      return result.stderr
    }
    expect(directSql(paymentVersion).match(/payment token sealing requires the control-plane Node migrator/g)).toHaveLength(2)
    const outboxVersion = [...migrations].find(([, sql]) => sql.includes('-- data-step: seal-payment-token-deletions'))![0]
    expect(directSql(outboxVersion).match(/payment token deletion sealing requires the control-plane Node migrator/g)).toHaveLength(2)
    expect(await constraints()).toEqual(before)
    expect((await pool.query("SELECT column_name,data_type FROM information_schema.columns WHERE table_name='payment_methods' AND column_name IN ('provider_token','token_fingerprint')")).rows)
      .toEqual([{ column_name: 'provider_token', data_type: 'text' }])
    expect((await pool.query('SELECT id,provider_token,status FROM payment_methods')).rows)
      .toEqual([{ id: ids.clearedCard, provider_token: null, status: 'removed' }])
    await card(pool, ids.activeCard, 'tok_active_061', 'active', true)
    await card(pool, ids.removedCard, 'tok_removed_061', 'removed', false)
    // The legacy check allowed an empty token for a removed card. This row sorts after both valid rows.
    await pool.query("UPDATE payment_methods SET provider_token='' WHERE id=$1", [ids.clearedCard])
    await expect(migrate(pool)).rejects.toThrow(`could not seal provider_token for payment method ${ids.clearedCard}; migration rolled back`)
    expect((await pool.query('SELECT max(version) AS version FROM schema_migrations')).rows[0].version).toBe(paymentVersion - 1)
    expect((await pool.query('SELECT provider_token,pg_typeof(provider_token)::text AS type FROM payment_methods WHERE id=$1', [ids.activeCard])).rows[0])
      .toEqual({ provider_token: 'tok_active_061', type: 'text' })
    expect((await pool.query("SELECT 1 FROM information_schema.columns WHERE table_name='payment_methods' AND column_name='token_fingerprint'")).rowCount).toBe(0)
    await pool.query('UPDATE payment_methods SET provider_token=NULL WHERE id=$1', [ids.clearedCard])
    await legacyDeletion(outboxIds.legacy, { ...metadata, token: 'synthetic-legacy-outbox-card' })
    await legacyDeletion(outboxIds.sealed, { ...metadata, provider: 'foreign', token: sealTokenDeletion(paymentTokenKeyring(process.env), outboxIds.sealed, 'synthetic-already-sealed-card') })
    await legacyDeletion(outboxIds.stripped, { ...metadata, provider: 'foreign' })
    await legacyDeletion(outboxIds.broken, { ...metadata, token: '' })
    sealedBefore = await outbox(outboxIds.sealed)
    strippedBefore = await outbox(outboxIds.stripped)
    const legacyBefore = await outbox(outboxIds.legacy)
    await expect(migrate(pool)).rejects.toThrow(`could not seal payment token deletion outbox row ${outboxIds.broken}; migration rolled back`)
    expect((await pool.query('SELECT max(version) AS version FROM schema_migrations')).rows[0].version).toBe(paymentVersion - 1)
    expect(await outbox(outboxIds.legacy)).toEqual(legacyBefore)
    for (const box of ['00', 'AA==']) {
      await pool.query("UPDATE commercial_outbox SET payload=jsonb_set(payload,'{token}',jsonb_build_object('box',$2::text)) WHERE id=$1", [outboxIds.broken, box])
      await expect(migrate(pool)).rejects.toThrow(`could not seal payment token deletion outbox row ${outboxIds.broken}; migration rolled back`)
      expect(await outbox(outboxIds.legacy)).toEqual(legacyBefore)
    }
    // A stripped row can exist before the migration. Keep it outside the fixture adapter's claim scope.
    await pool.query("UPDATE commercial_outbox SET payload=jsonb_set(payload-'token','{provider}',to_jsonb($2::text)) WHERE id=$1", [outboxIds.broken, 'foreign'])
    await migrate(pool)
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })

  it('seals legacy deletion payloads without changing metadata, preserves boxed and stripped rows, and lets the provider delete the migrated token', async () => {
    const migrated = await outbox(outboxIds.legacy)
    expect(migrated).toMatchObject({ status: 'pending', attempts: 0, payload: { ...metadata, token: { box: expect.any(String) } } })
    expect(JSON.stringify(migrated.payload)).not.toContain('synthetic-legacy-outbox-card')
    expect(openTokenDeletion(outboxIds.legacy, migrated.payload.token)).toBe('synthetic-legacy-outbox-card')
    expect(await outbox(outboxIds.sealed)).toEqual(sealedBefore)
    expect(await outbox(outboxIds.stripped)).toEqual(strippedBefore)
    await expect(legacyDeletion(randomUUID(), { ...metadata, token: 'synthetic-direct-write' })).rejects.toMatchObject({ constraint: 'commercial_outbox_payment_token_delete_box' })
    adapter.addToken('synthetic-legacy-outbox-card')
    expect(await processTokenDeletions(pool, adapter)).toBe(1)
    await expect(adapter.getToken('synthetic-legacy-outbox-card')).rejects.toMatchObject({ code: 'not_found' })
    expect(await outbox(outboxIds.legacy)).toMatchObject({ status: 'done', payload: metadata })
    expect((await outbox(outboxIds.legacy)).payload).not.toHaveProperty('token')
  })

  it('records both migrations and keeps every existing row', async () => {
    expect((await pool.query('SELECT version FROM schema_migrations WHERE version IN (62,63,64) ORDER BY version')).rows.map(r => r.version)).toEqual([62, 63, 64])
    const { rows } = await pool.query('SELECT id,status,provider_token,token_fingerprint,pg_typeof(provider_token)::text AS type FROM payment_methods')
    expect(rows).toHaveLength(3)
    for (const [id, status, token] of [[ids.activeCard, 'active', 'tok_active_061'], [ids.removedCard, 'removed', 'tok_removed_061']] as const) {
      const row = rows.find(row => row.id === id)
      expect(row).toMatchObject({ status, type: 'bytea' })
      expect(boxKeyId(row.provider_token)).toBe('k1')
      expect(row.provider_token.includes(Buffer.from(token))).toBe(false)
      expect(row.token_fingerprint).toHaveLength(32)
      expect(openPaymentToken(id, row.provider_token)).toBe(token)
      expect(() => openPaymentToken(ids.clearedCard, row.provider_token)).toThrow()
    }
    expect(rows.find(row => row.id === ids.clearedCard)).toMatchObject({ status: 'removed', provider_token: null, token_fingerprint: null })
    expect((await pool.query('SELECT status,provider_intent_ref,callback_secret,declined_payment_ref,save_card FROM payment_attempts WHERE id=$1', [ids.form])).rows[0])
      .toEqual({ status: 'pending', provider_intent_ref: 'intent_061', callback_secret: null, declined_payment_ref: null, save_card: true })
  })

  it('schema_064 gives the form attempt of an earlier database an actor of \'unknown\' and requires one wherever a card is to be kept', async () => {
    expect((await pool.query('SELECT opened_by,save_card FROM payment_attempts WHERE id=$1', [ids.form])).rows[0]).toEqual({ opened_by: 'unknown', save_card: true })
    await expect(pool.query('UPDATE payment_attempts SET opened_by=NULL WHERE id=$1', [ids.form])).rejects.toMatchObject({ constraint: 'payment_attempts_consent_actor_check' })
    await expect(pool.query("UPDATE payment_attempts SET opened_by='' WHERE id=$1", [ids.form])).rejects.toMatchObject({ constraint: 'payment_attempts_opened_by_check' })
  })

  it('schema_062 lets the removed row of an earlier database forget its token and still requires one of every other row', async () => {
    await pool.query('UPDATE payment_methods SET provider_token=NULL,token_fingerprint=NULL WHERE id=$1', [ids.removedCard])
    await expect(pool.query('UPDATE payment_methods SET provider_token=NULL,token_fingerprint=NULL WHERE id=$1', [ids.activeCard])).rejects.toMatchObject({ constraint: 'payment_methods_token_present_check' })
    await pool.query("UPDATE payment_attempts SET callback_secret=repeat('b',32) WHERE id=$1", [ids.form])
  })

  it('schema_063 puts a declined order back to awaiting payment and leaves no failed payment state', async () => {
    expect((await pool.query('SELECT count(*)::int AS n FROM orders WHERE payment_state NOT IN (\'awaiting_payment\',\'paid\')')).rows[0].n).toBe(0)
    await expect(pool.query("UPDATE orders SET payment_state='failed' WHERE id=$1", [ids.current])).rejects.toMatchObject({ constraint: 'orders_payment_state_check' })
  })

  it('schema_063 cancels an older declined order with its unpaid invoice and keeps only the latest one payable', async () => {
    const state = async (id: string) => (await pool.query('SELECT payment_state,cancelled FROM orders WHERE id=$1', [id])).rows[0]
    expect(await state(ids.declined)).toEqual({ payment_state: 'awaiting_payment', cancelled: true }) // superseded: never charged or dunned
    expect((await pool.query('SELECT status FROM invoices WHERE id=$1', [ids.olderInvoice])).rows[0].status).toBe('void')
    expect(await state(ids.current)).toEqual({ payment_state: 'awaiting_payment', cancelled: false }) // the latest one stays payable
    expect(await state(ids.paid)).toEqual({ payment_state: 'paid', cancelled: false })
  })

  it('schema_063 keeps the guard that a paid order never goes back to awaiting payment, and the immutable identity', async () => {
    await expect(pool.query("UPDATE orders SET payment_state='awaiting_payment' WHERE id=$1", [ids.paid])).rejects.toThrow('order_payment_regression')
    await expect(pool.query("UPDATE orders SET due_now_minor=1 WHERE id=$1", [ids.paid])).rejects.toThrow('order_identity_immutable')
  })
})
