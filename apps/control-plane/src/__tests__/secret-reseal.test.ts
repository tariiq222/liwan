import { createCipheriv, createHash, randomBytes, randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool, type PoolClient } from 'pg'
import { open, seal, totpBoxAad } from '../admin-auth/crypto.js'
import { KEY_AAD } from '../ai-provider/store.js'
import { migrate } from '../db.js'
import { resealAll } from '../reseal.js'
import { SEALED_COLUMNS } from '../sealed-columns.js'
import { openTokenDeletion, paymentTokenAad, paymentTokenFingerprint, sealPaymentToken, sealTokenDeletion, TOKEN_DELETE_KIND } from '../commercial/payment-token.js'
import type { Keyring } from '../shared/keyring.js'
import { testKeyring } from './helpers/keyring.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
const k1 = testKeyring(1, 'k1')
const k2Secret = Buffer.alloc(32, 2)
const both: Keyring = { currentId: 'k2', secrets: new Map([...k1.secrets, ['k2', k2Secret]]) }
const onlyK2: Keyring = { currentId: 'k2', secrets: new Map([['k2', k2Secret]]) }
const paymentK1 = testKeyring(5)
const paymentK2 = testKeyring(6, 'pay2')
const paymentBoth = { currentId: paymentK2.currentId, secrets: new Map([...paymentK1.secrets, ...paymentK2.secrets]) }
const LABEL_K1 = Buffer.from([2, 0x6b, 0x31])
const LABEL_K2 = Buffer.from([2, 0x6b, 0x32])

/** The box as it was before the keyring: `iv ‖ tag ‖ body`, no key id. */
function legacyBox(secret: Buffer, plain: string, aad: Buffer): Buffer {
  const iv = randomBytes(12)
  const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(secret).digest(), iv, { authTagLength: 16 })
  cipher.setAAD(aad)
  const body = Buffer.concat([cipher.update(plain), cipher.final()])
  return Buffer.concat([iv, cipher.getAuthTag(), body])
}

if (!url) describe.skip('sealed value keyring (requires CONTROL_TEST_DATABASE_URL)', () => {})
else describe('sealed value keyring', () => {
  const pool = new Pool({ connectionString: url })
  const k1Secret = k1.secrets.get('k1')!
  let accounts: number[]
  const totpBox = async (account: number) => (await pool.query('SELECT secret_box FROM vendor_totp WHERE account_id=$1', [account])).rows[0].secret_box as Buffer
  const aiBox = async (id: string) => (await pool.query('SELECT api_key_sealed FROM ai_provider WHERE id=$1', [id])).rows[0].api_key_sealed as Buffer | null

  /** Two accounts with an authenticator and two providers with a key, all sealed the old way, plus a provider with no key. */
  async function seedLegacy() {
    for (const [index, email] of ['a@liwanos.com', 'b@liwanos.com'].entries()) {
      const id = Number((await pool.query('INSERT INTO vendor_accounts(email, display_name) VALUES($1, $2) RETURNING id', [email, email])).rows[0].id)
      accounts.push(id)
      await pool.query('INSERT INTO vendor_totp(account_id, secret_box, confirmed_at) VALUES($1, $2, now())', [id, legacyBox(k1Secret, `totp-secret-${index}`, totpBoxAad(id))])
    }
    for (const id of ['one', 'two']) {
      await pool.query("INSERT INTO ai_provider(id, preset, provider, stream_usage, api_key_sealed, api_key_last4) VALUES($1, 'openai', 'openai', true, $2, 'abcd')", [id, legacyBox(k1Secret, `sk-${id}`, KEY_AAD)])
    }
    await pool.query("INSERT INTO ai_provider(id, preset, provider, stream_usage) VALUES('none', 'ollama', 'ollama', false)")
  }
  const label = (box: Buffer | null) => box?.subarray(0, 3)
  const empty = { by_key_id: {}, opened: 0, failed: 0 }
  const customers: string[] = []
  async function addCard(db: Pick<Pool | PoolClient, 'query'>, ring: Keyring, token: string, method = randomUUID()) {
    const customer = randomUUID()
    customers.push(customer)
    const { box, fingerprint } = sealPaymentToken(ring, method, token)
    await db.query('INSERT INTO customers(id,name) VALUES($1,$2)', [customer, 'Reseal fixture'])
    await db.query(`INSERT INTO payment_methods(id,customer_id,provider,mode,provider_token,token_fingerprint,brand,last_four,exp_month,exp_year,status,consent_at,consent_text_version,created_by)
      VALUES($1,$2,'simulator','simulator',$3,$4,'visa','4242',12,2030,'active',now(),'v1','test')`, [method, customer, box, fingerprint])
    return { method, box, fingerprint }
  }
  /** A pending card-token deletion whose token is sealed for its own row under `ring`; plain SQL, as a writer that bypasses the application writes it. */
  async function queueDeletion(db: Pick<Pool | PoolClient, 'query'>, ring: Keyring, token: string) {
    const id = randomUUID()
    const box = sealTokenDeletion(ring, id, token)
    await db.query('INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload) VALUES($1,$2,$3,$4,$5)',
      [id, TOKEN_DELETE_KIND, randomUUID(), `fence-${id}`, JSON.stringify({ provider: 'simulator', mode: 'simulator', token: box })])
    return { id, box }
  }

  beforeEach(async () => {
    await migrate(pool)
    await pool.query('TRUNCATE vendor_accounts CASCADE')
    await pool.query('TRUNCATE ai_route, ai_model, ai_provider')
    await pool.query('TRUNCATE payment_methods CASCADE')
    await pool.query('DELETE FROM commercial_outbox WHERE kind=$1', [TOKEN_DELETE_KIND])
    accounts = []
    vi.restoreAllMocks()
  })
  // The sealed rows hold keys of this test only; other suites on the same database must not meet them.
  afterEach(async () => {
    await pool.query('TRUNCATE vendor_accounts CASCADE')
    await pool.query('TRUNCATE ai_route, ai_model, ai_provider')
    await pool.query('TRUNCATE payment_methods CASCADE')
    await pool.query('DELETE FROM commercial_outbox WHERE kind=$1', [TOKEN_DELETE_KIND])
    await pool.query('DELETE FROM customers WHERE id=ANY($1::uuid[])', [customers.splice(0)])
  })
  afterAll(async () => { await pool.end() })

  // Never resealed: their one key is derived from LIWAN_DEMO_SECRET, not from a ring, and a CHECK of the table keeps them only while an entry
  // link is `sealed` or `ready`. That secret is rotated after `demo-drain`, which wipes every open link.
  const NOT_RESEALED = ['demo_handoffs.credentials_box', 'demo_handoffs.enter_token_box']
  it('lists every sealed column of the schema', async () => {
    const found = await pool.query("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema=current_schema() AND data_type='bytea' AND (column_name LIKE '%box%' OR column_name LIKE '%sealed%' OR column_name LIKE '%cipher%' OR column_name='provider_token')")
    expect(found.rows.map(row => `${row.table_name}.${row.column_name}`).sort()).toEqual([...SEALED_COLUMNS.filter(column => !column.outboxToken).map(column => `${column.table}.${column.column}`), ...NOT_RESEALED].sort())
  })

  it('labels the boxes written before the keyring as k1, leaves absent keys null, and opens them under the ring', async () => {
    await seedLegacy()
    const sql = await readFile(new URL('../migrations/schema_086.sql', import.meta.url), 'utf8')
    await pool.query(sql)
    for (const account of accounts) {
      expect(label(await totpBox(account))).toEqual(LABEL_K1)
      expect(open(k1, await totpBox(account), totpBoxAad(account)).toString()).toMatch(/^totp-secret-/)
    }
    expect(label(await aiBox('one'))).toEqual(LABEL_K1)
    expect(open(k1, (await aiBox('two'))!, KEY_AAD).toString()).toBe('sk-two')
    expect(await aiBox('none')).toBeNull()
  })

  it('writes new boxes under the current id', async () => {
    await seedLegacy()
    const box = seal(both, Buffer.from('x'), totpBoxAad(accounts[0]!))
    expect(label(box)).toEqual(LABEL_K2)
    expect(box.length).toBe(3 + 12 + 16 + 1)
  })

  it('re-seals k1 values to k2, proves it with k1 gone from the ring, and a rerun changes nothing', async () => {
    await seedLegacy()
    await pool.query(await readFile(new URL('../migrations/schema_086.sql', import.meta.url), 'utf8'))
    const before = [await totpBox(accounts[0]!), await totpBox(accounts[1]!), (await aiBox('one'))!, (await aiBox('two'))!]

    const check = await resealAll(pool, { admin: both, paymentTokens: paymentK1 }, true)
    expect(check).toEqual({ ok: false, census: { admin: { by_key_id: { k1: 4 }, opened: 4, failed: 0 }, paymentTokens: empty } })
    expect([await totpBox(accounts[0]!), await totpBox(accounts[1]!), (await aiBox('one'))!, (await aiBox('two'))!]).toEqual(before)

    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    const early = await resealAll(pool, { admin: onlyK2, paymentTokens: paymentK1 }, true)
    expect(early).toEqual({ ok: false, census: { admin: { by_key_id: { k1: 4 }, opened: 0, failed: 4 }, paymentTokens: empty } })
    expect(quiet).toHaveBeenCalledWith(expect.stringContaining('key id %s'), 'k1')

    expect(await resealAll(pool, { admin: both, paymentTokens: paymentK1 }, false)).toEqual({ ok: true, census: { admin: { by_key_id: { k1: 4 }, opened: 4, failed: 0 }, paymentTokens: empty } })
    const after = [await totpBox(accounts[0]!), await totpBox(accounts[1]!), (await aiBox('one'))!, (await aiBox('two'))!]
    for (const box of after) expect(label(box)).toEqual(LABEL_K2)
    expect(open(onlyK2, after[0]!, totpBoxAad(accounts[0]!)).toString()).toBe('totp-secret-0')
    expect(open(onlyK2, after[3]!, KEY_AAD).toString()).toBe('sk-two')

    expect(await resealAll(pool, { admin: onlyK2, paymentTokens: paymentK1 }, true)).toEqual({ ok: true, census: { admin: { by_key_id: { k2: 4 }, opened: 4, failed: 0 }, paymentTokens: empty } })
    expect(await resealAll(pool, { admin: onlyK2, paymentTokens: paymentK1 }, false)).toEqual({ ok: true, census: { admin: { by_key_id: { k2: 4 }, opened: 4, failed: 0 }, paymentTokens: empty } })
    expect([await totpBox(accounts[0]!), await totpBox(accounts[1]!), (await aiBox('one'))!, (await aiBox('two'))!]).toEqual(after)
  })

  it('uses the payment ring for payment boxes and rewrites the fingerprint with the box', async () => {
    await seedLegacy()
    await pool.query(await readFile(new URL('../migrations/schema_086.sql', import.meta.url), 'utf8'))
    const { method, fingerprint } = await addCard(pool, paymentK1, 'synthetic-saved-card')
    const admin = { by_key_id: { k1: 4 }, opened: 4, failed: 0 }
    expect(await resealAll(pool, { admin: k1, paymentTokens: paymentBoth }, true)).toEqual({ ok: false, census: { admin, paymentTokens: { by_key_id: { k1: 1 }, opened: 1, failed: 0 } } })
    expect((await resealAll(pool, { admin: k1, paymentTokens: paymentBoth }, false)).ok).toBe(true)
    expect(await resealAll(pool, { admin: k1, paymentTokens: paymentK2 }, true)).toEqual({ ok: true, census: { admin, paymentTokens: { by_key_id: { pay2: 1 }, opened: 1, failed: 0 } } })
    const saved = (await pool.query('SELECT provider_token,token_fingerprint FROM payment_methods WHERE id=$1', [method])).rows[0]
    expect(open(paymentK2, saved.provider_token, paymentTokenAad(method)).toString()).toBe('synthetic-saved-card')
    expect(saved.token_fingerprint).not.toEqual(fingerprint)
    expect(saved.token_fingerprint).toEqual(paymentTokenFingerprint(paymentK2.secrets.get('pay2')!, 'synthetic-saved-card'))
    await pool.query('UPDATE payment_methods SET token_fingerprint=$2 WHERE id=$1', [method, fingerprint])
    expect(await resealAll(pool, { admin: k1, paymentTokens: paymentK2 }, true)).toMatchObject({ ok: false, census: { paymentTokens: { opened: 0, failed: 1 } } })
  })

  it('blocks payment key retirement until a pending outbox box is resealed or stripped, without touching metadata', async () => {
    const id = randomUUID()
    const token = 'synthetic-delete-card'
    const box = sealTokenDeletion(paymentK1, id, token)
    const metadata = { provider: 'simulator', mode: 'simulator', card: { brand: 'visa', last_four: '4242' } }
    await pool.query('INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload) VALUES($1,$2,$3,$4,$5)',
      [id, TOKEN_DELETE_KIND, randomUUID(), 'remove-card', JSON.stringify({ ...metadata, token: box })])
    const payload = async () => (await pool.query('SELECT payload FROM commercial_outbox WHERE id=$1', [id])).rows[0].payload
    expect(await resealAll(pool, { paymentTokens: paymentBoth }, true)).toMatchObject({ ok: false, census: { paymentTokens: { by_key_id: { k1: 1 }, opened: 1, failed: 0 } } })
    expect(await payload()).toEqual({ ...metadata, token: box })
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(await resealAll(pool, { paymentTokens: paymentK2 }, true)).toMatchObject({ ok: false, census: { paymentTokens: { opened: 0, failed: 1 } } })
    quiet.mockRestore()
    expect((await resealAll(pool, { paymentTokens: paymentBoth }, false)).ok).toBe(true)
    expect(await resealAll(pool, { paymentTokens: paymentK2 }, true)).toMatchObject({ ok: true, census: { paymentTokens: { by_key_id: { pay2: 1 }, opened: 1, failed: 0 } } })
    const resealed = await payload()
    expect(resealed).toEqual({ ...metadata, token: { box: expect.any(String) } })
    expect(openTokenDeletion(id, resealed.token, paymentK2)).toBe(token)
    await pool.query("UPDATE commercial_outbox SET status='done',payload=payload-'token' WHERE id=$1", [id])
    expect((await resealAll(pool, { paymentTokens: paymentK2 }, true)).census.paymentTokens).toMatchObject(empty)
  })

  it('refuses the same payment key ID with the wrong secret', async () => {
    await addCard(pool, paymentK1, 'synthetic-saved-card')
    const result = await resealAll(pool, { paymentTokens: testKeyring(42, paymentK1.currentId) }, true)
    expect(result).toEqual({ ok: false, census: { admin: empty, paymentTokens: { by_key_id: { k1: 1 }, opened: 0, failed: 1 } } })
  })

  it('counts prototype-shaped key IDs without mixing the rings', async () => {
    const paymentTokens = testKeyring(8, '__proto__')
    const admin = testKeyring(9, 'constructor')
    const account = (await pool.query("INSERT INTO vendor_accounts(email,display_name) VALUES('safe@test.example','Safe') RETURNING id")).rows[0].id
    await pool.query('INSERT INTO vendor_totp(account_id,secret_box,confirmed_at) VALUES($1,$2,now())',
      [account, seal(admin, Buffer.from('test'), totpBoxAad(Number(account)))])
    await addCard(pool, paymentTokens, 'opaque-token')
    const result = await resealAll(pool, { admin, paymentTokens }, true)
    expect(result.ok).toBe(true)
    expect(Object.entries(result.census.admin.by_key_id)).toEqual([['constructor', 1]])
    expect(Object.entries(result.census.paymentTokens.by_key_id)).toEqual([['__proto__', 1]])
  })

  it('reports a fingerprint conflict by row ID, leaves its box unchanged and keeps scanning', async () => {
    const old = await addCard(pool, paymentK1, 'duplicated-token', '00000000-0000-4000-8000-000000000010')
    await addCard(pool, paymentK2, 'duplicated-token')
    await addCard(pool, paymentK1, 'distinct-token', 'ffffffff-ffff-4fff-bfff-ffffffffffff')
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(await resealAll(pool, { paymentTokens: paymentBoth }, false)).toEqual({ ok: false, census: {
      admin: empty, paymentTokens: { by_key_id: { k1: 2, pay2: 1 }, opened: 2, failed: 1 },
    } })
    expect(log).toHaveBeenCalledWith(expect.stringContaining('fingerprint conflict'), old.method)
    expect((await pool.query('SELECT provider_token,token_fingerprint FROM payment_methods WHERE id=$1', [old.method])).rows[0]).toEqual({ provider_token: old.box, token_fingerprint: old.fingerprint })
  })

  it('waits for an in-flight writer and rejects retirement if that writer inserts an old box', async () => {
    const writer = await pool.connect()
    let checking: ReturnType<typeof resealAll> | undefined
    try {
      await writer.query('BEGIN')
      await addCard(writer, paymentK1, 'in-flight-old-key-token')
      checking = resealAll(pool, { paymentTokens: paymentBoth }, true)
      await vi.waitFor(async () => {
        const waiting = await pool.query("SELECT 1 FROM pg_locks WHERE locktype='advisory' AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) AND classid=1414482756 AND objid=1 AND mode='ExclusiveLock' AND NOT granted")
        expect(waiting.rowCount).toBe(1)
      })
      await writer.query('COMMIT')
      expect(await checking).toEqual({ ok: false, census: { admin: empty, paymentTokens: { by_key_id: { k1: 1 }, opened: 1, failed: 0 } } })
    } finally {
      await writer.query('ROLLBACK')
      writer.release()
      await checking?.catch(() => {})
    }
  })

  it('blocks an old-key insert started after the check has enumerated the payment rows', async () => {
    await addCard(pool, paymentK2, 'current-key-token')
    const checker = new Pool({ connectionString: url, max: 1 })
    let snapshotTaken = false
    let releaseCheck: () => void = () => {}
    const holdCheck = new Promise<void>(resolve => { releaseCheck = resolve })
    checker.on('connect', client => {
      const original = client.query.bind(client)
      // Pause only the test's check connection, after PostgreSQL has returned the enumerated keys.
      vi.spyOn(client, 'query').mockImplementation(((sql: string, values?: unknown[]) => {
        const result = original(sql, values)
        if (!sql.startsWith('SELECT "id"::text AS key FROM "payment_methods"')) return result
        return result.then(async rows => {
          snapshotTaken = true
          await holdCheck
          return rows
        })
      }) as typeof client.query)
    })
    const checking = resealAll(checker, { paymentTokens: paymentBoth }, true)
    let writing: ReturnType<typeof addCard> | undefined
    let writerFinished = false
    try {
      await vi.waitFor(() => expect(snapshotTaken).toBe(true), { timeout: 3000 })
      writing = addCard(pool, paymentK1, 'after-snapshot-old-key-token')
      void writing.then(() => { writerFinished = true }, () => { writerFinished = true })
      await vi.waitFor(async () => {
        const waiting = await pool.query("SELECT 1 FROM pg_locks WHERE locktype='advisory' AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) AND classid=1414482756 AND objid=1 AND mode='ShareLock' AND NOT granted")
        expect(waiting.rowCount).toBe(1)
      }, { timeout: 3000 })
      expect(writerFinished).toBe(false)
      releaseCheck()
      expect(await checking).toEqual({ ok: true, census: { admin: empty, paymentTokens: { by_key_id: { pay2: 1 }, opened: 1, failed: 0 } } })
      await writing
      expect((await resealAll(pool, { paymentTokens: paymentBoth }, true)).ok).toBe(false)
    } finally {
      releaseCheck()
      await Promise.allSettled([checking, writing])
      await checker.end()
    }
  }, 10_000)

  it('waits for an in-flight deletion job writer and rejects retirement if that writer inserts an old box', async () => {
    const writer = await pool.connect()
    let checking: ReturnType<typeof resealAll> | undefined
    try {
      await writer.query('BEGIN')
      await queueDeletion(writer, paymentK1, 'in-flight-old-key-outbox-token')
      checking = resealAll(pool, { paymentTokens: paymentBoth }, true)
      await vi.waitFor(async () => {
        const waiting = await pool.query("SELECT 1 FROM pg_locks WHERE locktype='advisory' AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) AND classid=1414482756 AND objid=1 AND mode='ExclusiveLock' AND NOT granted")
        expect(waiting.rowCount).toBe(1)
      })
      await writer.query('COMMIT')
      expect(await checking).toEqual({ ok: false, census: { admin: empty, paymentTokens: { by_key_id: { k1: 1 }, opened: 1, failed: 0 } } })
    } finally {
      await writer.query('ROLLBACK')
      writer.release()
      await checking?.catch(() => {})
    }
  })

  it('blocks an old-key deletion job insert started after the check has enumerated the outbox rows', async () => {
    await queueDeletion(pool, paymentK2, 'current-key-outbox-token')
    const checker = new Pool({ connectionString: url, max: 1 })
    let snapshotTaken = false
    let releaseCheck: () => void = () => {}
    const holdCheck = new Promise<void>(resolve => { releaseCheck = resolve })
    checker.on('connect', client => {
      const original = client.query.bind(client)
      // Pause only the test's check connection, after PostgreSQL has returned the enumerated keys.
      vi.spyOn(client, 'query').mockImplementation(((sql: string, values?: unknown[]) => {
        const result = original(sql, values)
        if (!sql.startsWith('SELECT "id"::text AS key FROM "commercial_outbox"')) return result
        return result.then(async rows => {
          snapshotTaken = true
          await holdCheck
          return rows
        })
      }) as typeof client.query)
    })
    const checking = resealAll(checker, { paymentTokens: paymentBoth }, true)
    let writing: ReturnType<typeof queueDeletion> | undefined
    let writerFinished = false
    try {
      await vi.waitFor(() => expect(snapshotTaken).toBe(true), { timeout: 3000 })
      writing = queueDeletion(pool, paymentK1, 'after-snapshot-old-key-outbox-token')
      void writing.then(() => { writerFinished = true }, () => { writerFinished = true })
      await vi.waitFor(async () => {
        const waiting = await pool.query("SELECT 1 FROM pg_locks WHERE locktype='advisory' AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) AND classid=1414482756 AND objid=1 AND mode='ShareLock' AND NOT granted")
        expect(waiting.rowCount).toBe(1)
      }, { timeout: 3000 })
      expect(writerFinished).toBe(false)
      releaseCheck()
      expect(await checking).toEqual({ ok: true, census: { admin: empty, paymentTokens: { by_key_id: { pay2: 1 }, opened: 1, failed: 0 } } })
      await writing
      expect((await resealAll(pool, { paymentTokens: paymentBoth }, true)).ok).toBe(false)
    } finally {
      releaseCheck()
      await Promise.allSettled([checking, writing])
      await checker.end()
    }
  }, 10_000)

  it('refuses a box copied to another row, counts it as failed and leaves it as it is', async () => {
    await seedLegacy()
    await pool.query(await readFile(new URL('../migrations/schema_086.sql', import.meta.url), 'utf8'))
    const first = await totpBox(accounts[0]!)
    await pool.query('UPDATE vendor_totp SET secret_box=$2 WHERE account_id=$1', [accounts[1], first])
    expect(() => open(k1, first, totpBoxAad(accounts[1]!))).toThrow()
    const result = await resealAll(pool, { admin: both, paymentTokens: paymentK1 }, false)
    expect(result).toEqual({ ok: false, census: { admin: { by_key_id: { k1: 4 }, opened: 3, failed: 1 }, paymentTokens: empty } })
    expect(await totpBox(accounts[1]!)).toEqual(first)
  })

  it('counts a value that names an unknown key id or is unreadable as failed', async () => {
    await seedLegacy()
    await pool.query(await readFile(new URL('../migrations/schema_086.sql', import.meta.url), 'utf8'))
    const unknown = Buffer.concat([Buffer.from([2]), Buffer.from('k9'), (await totpBox(accounts[0]!)).subarray(3)])
    await pool.query('UPDATE vendor_totp SET secret_box=$2 WHERE account_id=$1', [accounts[0], unknown])
    await pool.query("UPDATE ai_provider SET api_key_sealed='\\x00' WHERE id='one'")
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    const result = await resealAll(pool, { admin: both, paymentTokens: paymentK1 }, true)
    expect(result).toEqual({ ok: false, census: { admin: { by_key_id: { k9: 1, k1: 2, unreadable: 1 }, opened: 2, failed: 2 }, paymentTokens: empty } })
    expect(quiet.mock.calls.flat().join(' ')).toContain('k9')
  })
})
