import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { AUDIT_ACTIONS } from '@liwan/commercial-contracts'
import { ArchiveAbort, checkJson, secretShape } from '../billing-archive/canonical.js'
import { ANCHOR_TABLES, BILLING_ACTION_PREFIXES, BILLING_ACTIONS, NOT_BILLING, TABLES } from '../billing-archive/registry.js'
import { proveCoverage, Snapshot } from '../billing-archive/snapshot.js'
import { createFixtureDb, hasDatabase, type FixtureDb } from './billing-archive-fixtures.js'

vi.setConfig({ testTimeout: 60_000 })

describe('billing archive registry', () => {
  it('knows every billing audit action the control plane writes, and no other', () => {
    const billing = AUDIT_ACTIONS.filter(action => BILLING_ACTION_PREFIXES.some(prefix => action.startsWith(prefix)))
    expect([...BILLING_ACTIONS].sort()).toEqual([...billing].sort())
  })

  it('declares each table once, archived or not, with columns that are either emitted or withheld', () => {
    const names = [...TABLES.map(t => t.name), ...NOT_BILLING.map(t => t.name)]
    expect(new Set(names).size).toBe(names.length)
    for (const table of TABLES) {
      const emitted = table.columns.map(c => c.name)
      expect(new Set(emitted).size, table.name).toBe(emitted.length)
      for (const w of table.withheld) expect(emitted, `${table.name}.${w.column}`).not.toContain(w.column)
      for (const key of table.key) expect(emitted, `${table.name} key ${key}`).toContain(key)
      for (const ref of table.refs ?? []) {
        expect(emitted, `${table.name}.${ref.column}`).toContain(ref.column)
        for (const to of ref.to) { const [t, c] = to.split('.'); expect(TABLES.find(x => x.name === t)?.columns.map(x => x.name), to).toContain(c) }
      }
    }
    for (const anchor of ANCHOR_TABLES) expect(TABLES.map(t => t.name)).toContain(anchor)
  })

  it('withholds the credential and personal columns by name, each with a reason', () => {
    const withheld = (table: string) => TABLES.find(t => t.name === table)!.withheld
    expect(withheld('payment_attempts').map(w => w.column)).toEqual(expect.arrayContaining(['callback_secret', 'redirect_url', 'provider_intent_ref']))
    expect(withheld('payment_methods').map(w => w.column)).toEqual(expect.arrayContaining(['provider_token', 'token_fingerprint', 'exp_month', 'exp_year']))
    expect(withheld('customers').map(w => w.column)).toEqual(expect.arrayContaining(['admin_name', 'admin_login']))
    expect(withheld('tenant_deletion_requests').map(w => w.column)).toEqual(expect.arrayContaining(['code_hash', 'plan', 'requested_from', 'confirmed_from', 'withdrawn_from']))
    for (const table of TABLES) for (const w of table.withheld) expect(w.reason.length, `${table.name}.${w.column}`).toBeGreaterThan(10)
  })

  it('refuses an unknown or denied JSON key by path and never names the value', () => {
    const where = { table: 't', column: 'c', pk: 'k1' }
    expect(() => checkJson('{"a":{"b":"SECRET-VALUE"}}', { a: { c: true } }, where)).toThrow(/unknown key a\.b in t\.c \(pk k1\)/)
    try { checkJson('{"a":{"b":"SECRET-VALUE"}}', { a: { c: true } }, where) } catch (error) { expect((error as Error).message).not.toContain('SECRET-VALUE') }
    expect(() => checkJson('{"m":{"email":"x"}}', { m: { '*': true } }, where)).toThrow(/denied key m\.\*/)
    expect(() => checkJson('{"email":"x"}', { email: true }, where)).not.toThrow()
    expect(() => checkJson('[{"k":1},{"k":2}]', { k: true }, where)).not.toThrow()
  })

  it('recognises the secret shapes by label only', () => {
    expect(secretShape('sk_live_abc')).toBe('live or test provider key')
    expect(secretShape('call with Bearer abc')).toBe('bearer credential')
    expect(secretShape('eyJhbGciOiJIUzI1NiJ9.payload')).toBe('JWT')
    expect(secretShape(['-----BEGIN', 'PRIVATE', 'KEY-----'].join(' '))).toBe('PEM block')
    const box = Buffer.concat([Buffer.from([5]), Buffer.from('ring1'), Buffer.alloc(12), Buffer.alloc(16), Buffer.from('body')]).toString('base64')
    expect(secretShape(box)).toBe('sealed box')
    expect(secretShape('a'.repeat(64))).toBeNull()
    expect(secretShape('plain customer name')).toBeNull()
  })
})

const suite = hasDatabase ? describe : describe.skip
suite('billing archive coverage proof on the real schema', () => {
  let fx: FixtureDb
  beforeAll(async () => { fx = await createFixtureDb('reg') })
  afterAll(async () => { await fx?.cleanup() })
  const prove = async () => { const snapshot = await Snapshot.open(fx.readerUrl); try { return await proveCoverage(snapshot) } finally { await snapshot.close() } }

  it('matches every table, column and type of migrations 001..098', async () => {
    const coverage = await prove()
    expect(coverage.externalReferences.length).toBeGreaterThan(0)
  })

  it('aborts on a table nobody declared, even one the role cannot read', async () => {
    await fx.pool.query('CREATE TABLE zz_undeclared(id int)')
    try { await expect(prove()).rejects.toThrow(/undeclared relation: zz_undeclared/) } finally { await fx.pool.query('DROP TABLE zz_undeclared') }
  })

  it('aborts on a column nobody declared', async () => {
    await fx.pool.query('ALTER TABLE invoices ADD COLUMN zz_extra int')
    try { await expect(prove()).rejects.toThrow(/undeclared column: invoices.zz_extra/) } finally { await fx.pool.query('ALTER TABLE invoices DROP COLUMN zz_extra') }
  })

  it('aborts on a schema version the registry was not written for', async () => {
    await fx.pool.query('INSERT INTO schema_migrations(version) VALUES(99)')
    try { await expect(prove()).rejects.toThrow(/schema version 99/) } finally { await fx.pool.query('DELETE FROM schema_migrations WHERE version = 99') }
  })

  it('aborts when a table outside the archive points at an archived one', async () => {
    await fx.pool.query('ALTER TABLE received_events ADD COLUMN zz_order uuid REFERENCES orders(id)')
    try { await expect(prove()).rejects.toThrow(/received_events\.zz_order -> orders/) } finally { await fx.pool.query('ALTER TABLE received_events DROP COLUMN zz_order') }
  })

  it('is an ArchiveAbort, which the CLI reports as a refusal', async () => {
    await fx.pool.query('CREATE TABLE zz_again(id int)')
    try { await expect(prove()).rejects.toBeInstanceOf(ArchiveAbort) } finally { await fx.pool.query('DROP TABLE zz_again') }
  })
})
