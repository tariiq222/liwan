import { createCipheriv, createHash, randomBytes } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { open, seal, totpBoxAad } from '../admin-auth/crypto.js'
import { KEY_AAD } from '../ai-provider/store.js'
import { migrate } from '../db.js'
import { resealAll } from '../reseal.js'
import { SEALED_COLUMNS } from '../sealed-columns.js'
import type { Keyring } from '../shared/keyring.js'
import { testKeyring } from './helpers/keyring.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
const k1 = testKeyring(1, 'k1')
const k2Secret = Buffer.alloc(32, 2)
const both: Keyring = { currentId: 'k2', secrets: new Map([...k1.secrets, ['k2', k2Secret]]) }
const onlyK2: Keyring = { currentId: 'k2', secrets: new Map([['k2', k2Secret]]) }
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

  beforeEach(async () => {
    await migrate(pool)
    await pool.query('TRUNCATE vendor_accounts CASCADE')
    await pool.query('TRUNCATE ai_route, ai_model, ai_provider')
    accounts = []
    vi.restoreAllMocks()
  })
  // The sealed rows hold keys of this test only; other suites on the same database must not meet them.
  afterEach(async () => {
    await pool.query('TRUNCATE vendor_accounts CASCADE')
    await pool.query('TRUNCATE ai_route, ai_model, ai_provider')
  })
  afterAll(async () => { await pool.end() })

  it('lists every sealed column of the schema', async () => {
    const found = await pool.query("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema=current_schema() AND data_type='bytea' AND (column_name LIKE '%box%' OR column_name LIKE '%sealed%' OR column_name LIKE '%cipher%')")
    expect(found.rows.map(row => `${row.table_name}.${row.column_name}`).sort()).toEqual(SEALED_COLUMNS.map(column => `${column.table}.${column.column}`).sort())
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

    const check = await resealAll(pool, both, true)
    expect(check).toEqual({ ok: false, census: { by_key_id: { k1: 4 }, opened: 4, failed: 0 } })
    expect([await totpBox(accounts[0]!), await totpBox(accounts[1]!), (await aiBox('one'))!, (await aiBox('two'))!]).toEqual(before)

    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    const early = await resealAll(pool, onlyK2, true)
    expect(early).toEqual({ ok: false, census: { by_key_id: { k1: 4 }, opened: 0, failed: 4 } })
    expect(quiet).toHaveBeenCalledWith(expect.stringContaining('key id %s'), 'k1')

    expect(await resealAll(pool, both, false)).toEqual({ ok: true, census: { by_key_id: { k1: 4 }, opened: 4, failed: 0 } })
    const after = [await totpBox(accounts[0]!), await totpBox(accounts[1]!), (await aiBox('one'))!, (await aiBox('two'))!]
    for (const box of after) expect(label(box)).toEqual(LABEL_K2)
    expect(open(onlyK2, after[0]!, totpBoxAad(accounts[0]!)).toString()).toBe('totp-secret-0')
    expect(open(onlyK2, after[3]!, KEY_AAD).toString()).toBe('sk-two')

    expect(await resealAll(pool, onlyK2, true)).toEqual({ ok: true, census: { by_key_id: { k2: 4 }, opened: 4, failed: 0 } })
    expect(await resealAll(pool, onlyK2, false)).toEqual({ ok: true, census: { by_key_id: { k2: 4 }, opened: 4, failed: 0 } })
    expect([await totpBox(accounts[0]!), await totpBox(accounts[1]!), (await aiBox('one'))!, (await aiBox('two'))!]).toEqual(after)
  })

  it('refuses a box copied to another row, counts it as failed and leaves it as it is', async () => {
    await seedLegacy()
    await pool.query(await readFile(new URL('../migrations/schema_086.sql', import.meta.url), 'utf8'))
    const first = await totpBox(accounts[0]!)
    await pool.query('UPDATE vendor_totp SET secret_box=$2 WHERE account_id=$1', [accounts[1], first])
    expect(() => open(k1, first, totpBoxAad(accounts[1]!))).toThrow()
    const result = await resealAll(pool, both, false)
    expect(result).toEqual({ ok: false, census: { by_key_id: { k1: 4 }, opened: 3, failed: 1 } })
    expect(await totpBox(accounts[1]!)).toEqual(first)
  })

  it('counts a value that names an unknown key id or is unreadable as failed', async () => {
    await seedLegacy()
    await pool.query(await readFile(new URL('../migrations/schema_086.sql', import.meta.url), 'utf8'))
    const unknown = Buffer.concat([Buffer.from([2]), Buffer.from('k9'), (await totpBox(accounts[0]!)).subarray(3)])
    await pool.query('UPDATE vendor_totp SET secret_box=$2 WHERE account_id=$1', [accounts[0], unknown])
    await pool.query("UPDATE ai_provider SET api_key_sealed='\\x00' WHERE id='one'")
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    const result = await resealAll(pool, both, true)
    expect(result).toEqual({ ok: false, census: { by_key_id: { k9: 1, k1: 2, unreadable: 1 }, opened: 2, failed: 2 } })
    expect(quiet.mock.calls.flat().join(' ')).toContain('k9')
  })
})
