import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { AUDIT_ACTIONS, catalogApplicationSchema, catalogFeatureSchema } from '@liwan/commercial-contracts'
import { MODULE_CHOICE_FAULT_KEYS } from '@liwan/commercial-contracts/server'
import { ArchiveAbort, checkJson, secretShape, serializeRow } from '../billing-archive/canonical.js'
import { runCli } from '../billing-archive/cli.js'
import { grantStatements } from '../billing-archive/grants.js'
import { invoiceNumbersFromFiles } from '../billing-archive/manifest.js'
import { ANCHOR_TABLES, AUDIT_METADATA_KEYS, BILLING_ACTION_PREFIXES, BILLING_ACTIONS, NOT_BILLING, SCHEMA_VERSION, TABLES, tableSpec } from '../billing-archive/registry.js'
import { proveCoverage, Snapshot } from '../billing-archive/snapshot.js'
import { subscriptionSnapshotSchema } from '../events/catalogue.js'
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
    expect(withheld('payment_attempts').map(w => w.column)).toEqual(['callback_secret', 'redirect_url'])
    // the provider's intent id is the one provider link of a form attempt and pays nothing without the vendor's keys: it is archived
    expect(tableSpec('payment_attempts').columns.map(c => c.name)).toContain('provider_intent_ref')
    expect(withheld('payment_methods').map(w => w.column)).toEqual(expect.arrayContaining(['provider_token', 'token_fingerprint', 'exp_month', 'exp_year']))
    expect(withheld('customers').map(w => w.column)).toEqual(expect.arrayContaining(['admin_name', 'admin_login']))
    expect(withheld('tenant_deletion_requests').map(w => w.column)).toEqual(expect.arrayContaining(['code_hash', 'plan', 'requested_from', 'confirmed_from', 'withdrawn_from']))
    expect(withheld('shared_onboardings').map(w => w.column)).toEqual(expect.arrayContaining(['admin_name', 'admin_login', 'founding', 'founding_sha256']))
    for (const table of TABLES) for (const w of table.withheld) expect(w.reason.length, `${table.name}.${w.column}`).toBeGreaterThan(10)
  })

  it('places every key of a Liwan subscription snapshot: archived or withheld, and the portal link withheld', () => {
    const spec = tableSpec('billing_source_subscriptions')
    const tree = spec.columns.find(c => c.name === 'snapshot')!.json!.tree as Record<string, Record<string, unknown>>
    const withheld = spec.withheld.map(w => w.column)
    const placed = (kept: object, path: string) => [...Object.keys(kept), ...withheld.filter(w => w.startsWith(`${path}.`) && !w.slice(path.length + 1).includes('.')).map(w => w.slice(path.length + 1))].sort()
    expect(placed(tree, 'snapshot')).toEqual(Object.keys(subscriptionSnapshotSchema.shape).sort())
    expect(placed(tree.company_profile!, 'snapshot.company_profile')).toEqual(Object.keys(subscriptionSnapshotSchema.shape.company_profile.shape).sort())
    expect(placed(tree.customer!, 'snapshot.customer')).toEqual(Object.keys(subscriptionSnapshotSchema.shape.customer.shape).sort())
    expect(placed(tree.lines!, 'snapshot.lines')).toEqual(Object.keys(subscriptionSnapshotSchema.shape.lines.element.shape).sort())
    expect(withheld).toEqual(expect.arrayContaining(['snapshot.customer_portal_url', 'snapshot.admin']))
  })

  it.each<{ table: string; row: Record<string, string | null>; hidden: string[] }>([
    { table: 'billing_source_founding_retries',
      row: { subscription_id: '41', source_revision: '3', retry_before: '2026-12-31T00:00:00.000000Z', requested_at: '2026-12-29T00:00:00.000000Z', state: 'approved', completed_at: '2026-12-29T00:01:00.000000Z' },
      hidden: ['job_id', 'request_id', 'queued_fence', 'issuer', 'actor_uid', 'operator', 'reason', 'error'] },
    { table: 'billing_source_founding_executions',
      row: { subscription_id: '41', source_revision: '3', request_id: '00000000-0000-4000-8000-000000000401', control_tenant_id: '00000000-0000-4000-8000-000000000004', deadline_at: '2026-12-31T00:00:00.000000Z', state: 'confirmed_held', created_at: '2026-12-29T00:00:00.000000Z', updated_at: '2026-12-29T00:01:00.000000Z' },
      hidden: ['job_id', 'attempt_id', 'fence', 'payload_digest', 'founding_digest', 'database_name', 'filestore', 'host', 'execution_id', 'generation', 'closure_receipt_id'] },
  ])('keeps the delivery evidence of $table without reading or emitting its operational identity', ({ table, row, hidden }) => {
    const spec = tableSpec(table)
    const record = { ...row, ...Object.fromEntries(hidden.map(column => [column, 'sk_live_OPERATIONAL_SECRET'])) }
    expect(JSON.parse(serializeRow(spec, record))).toEqual(row)
    const grant = grantStatements('archive_reader').find(sql => sql.endsWith(`ON "${table}" TO archive_reader;`))!
    expect(grant).toBeDefined()
    for (const column of hidden) {
      expect(grant).not.toContain(`"${column}"`)
      expect(spec.withheld.map(w => w.column)).toContain(column)
    }
  })

  it('lets the modules and limit overrides of a line and every key of a refused choice through', () => {
    const treeOf = (table: string, column: string) => tableSpec(table).columns.find(c => c.name === column)!.json!.tree
    const where = { table: 't', column: 'c', pk: 'k1' }
    const lines = [{ product_code: 'APP-PEOPLE', quantity: 1, free_until: null, options: ['fieldwork.maps', 'fieldwork.routes'], limits: { 'inbox.channels': 2 } }, { product_code: 'APP-CRM', quantity: 1, free_until: null, options: [] }]
    expect(() => checkJson(JSON.stringify({ lines }), treeOf('billing_source_subscriptions', 'snapshot'), where)).not.toThrow()
    const detail = { hold: 'compile_refused', code: 'module_requirement_missing', ...Object.fromEntries(MODULE_CHOICE_FAULT_KEYS.map(key => [key, 'fieldwork.maps'])) }
    expect(() => checkJson(JSON.stringify(detail), treeOf('billing_source_issues', 'detail'), where)).not.toThrow()
  })

  it('names every key a stored catalog release may carry, so a key the contract gains cannot stop the export', () => {
    const tree = tableSpec('catalog_releases').columns.find(c => c.name === 'applications')!.json!.tree as Record<string, Record<string, unknown>>
    expect(Object.keys(tree).sort()).toEqual(Object.keys(catalogApplicationSchema.shape).sort())
    expect(Object.keys(tree.features!).sort()).toEqual(Object.keys(catalogFeatureSchema.shape).sort())
  })

  it('refuses an unknown or denied JSON key by path and never names the value', () => {
    const where = { table: 't', column: 'c', pk: 'k1' }
    expect(() => checkJson('{"a":{"b":"SECRET-VALUE"}}', { a: { c: true } }, where)).toThrow(/unknown key a\.b in t\.c \(pk k1\)/)
    try { checkJson('{"a":{"b":"SECRET-VALUE"}}', { a: { c: true } }, where) } catch (error) { expect((error as Error).message).not.toContain('SECRET-VALUE') }
    expect(() => checkJson('{"m":{"email":"x"}}', { m: { '*': true } }, where)).toThrow(/denied key m\.\*/)
    expect(() => checkJson('{"email":"x"}', { email: true }, where)).not.toThrow()
    expect(() => checkJson('[{"k":1},{"k":2}]', { k: true }, where)).not.toThrow()
  })

  it('does not let a key of Object.prototype past the allow-list, the deny-list or the secret scan', () => {
    const where = { table: 't', column: 'c', pk: 'k1' }
    const tree = { a: true as const }
    for (const text of ['{"constructor":{"email":"a@b"}}', '{"toString":{"admin_login":"x"}}', '{"constructor":{"x":"sk_live_abc"}}', '{"valueOf":1}', '{"hasOwnProperty":"sk_live_abc"}', '{"__proto__":{"a":1}}'])
      expect(() => checkJson(text, tree, where), text).toThrow(/unknown key/)
    // a wildcard still stands for any key of a map, those names included, and its children are checked
    const map = { m: { '*': { a: true as const } } }
    expect(() => checkJson('{"m":{"constructor":{"a":1}}}', map, where)).not.toThrow()
    expect(() => checkJson('{"m":{"constructor":{"constructor":1}}}', map, where)).toThrow(/unknown key m\.\*\.constructor/)
    expect(() => checkJson('{"m":{"toString":{"a":"sk_live_abc"}}}', map, where)).toThrow(/live or test provider key/)
    expect(() => checkJson('{"m":{"toString":{"email":"x"}}}', { m: { '*': true } }, where)).toThrow(/denied key m\.\*\.email/)
  })

  it('archives plan and bundle audit actions and keeps the payment ids of the audit metadata', () => {
    expect(BILLING_ACTION_PREFIXES).toEqual(expect.arrayContaining(['plan.', 'bundle.']))
    expect(BILLING_ACTIONS).toEqual(expect.arrayContaining(['plan.publish', 'bundle.withdraw']))
    expect(BILLING_ACTIONS).toEqual(expect.arrayContaining(['entitlement.manual_granted', 'tenant.billing_source_adopted', 'tenant.vendor_suspended', 'tenant.vendor_resumed', 'subscription.billing_source_activated', 'subscription.billing_source_deactivated',
      'tenant.billing_source_founding_reserved', 'subscription.billing_source_founding_mode_changed']))
    expect(AUDIT_METADATA_KEYS).toEqual(expect.arrayContaining(['payment_id', 'provider_ref', 'void_invoice_ids', 'consent_text_version', 'target_revision_id']))
  })

  it('prints the grants of a read-only role from the registry, real columns only, and refuses a bad role name', () => {
    const sql = grantStatements('archive_reader').join('\n')
    expect(sql).toContain('GRANT USAGE ON SCHEMA public TO archive_reader;')
    expect(sql).toContain('GRANT SELECT ON "invoice_number_seq" TO archive_reader;')
    expect(sql).toContain('GRANT SELECT ("restored_at") ON "control_plane_state" TO archive_reader;')
    expect(sql).toMatch(/GRANT SELECT \([^)]*"content"[^)]*\) ON "payment_receipts"/)
    expect(sql).toMatch(/GRANT SELECT \([^)]*"provider_intent_ref"[^)]*\) ON "payment_attempts"/)
    expect(sql).toMatch(/GRANT SELECT \([^)]*"version"[^)]*\) ON "schema_migrations"/)
    // withheld and derived names are not database columns the role may read
    for (const name of ['provider_token', 'callback_secret', 'redirect_url', 'token_fingerprint', 'admin_login', 'code_hash', 'founding', 'founding_sha256', 'token_present', 'seller_resolved', 'seller_source', 'evaluated_at', '"file"']) expect(sql, name).not.toContain(name.startsWith('"') ? name : `"${name}"`)
    for (const bad of ['', 'Reader', '1reader', 'a-b', 'a b', 'x;DROP', 'a"b']) expect(() => grantStatements(bad), bad).toThrow(ArchiveAbort)
  })

  it('refuses to print grants when a withheld JSON path sits under a column the role would read whole, unless the registry strips it in SQL', () => {
    const outbox = TABLES.find(t => t.name === 'commercial_outbox')!
    expect(outbox.withheld.map(w => w.column)).toEqual(['payload.error', 'payload.token'])
    expect(() => grantStatements('archive_reader')).not.toThrow()
    const customers = TABLES.find(t => t.name === 'customers')!
    customers.withheld.push({ column: 'name.first', reason: 'a withheld path under a plain column the role reads whole' })
    try { expect(() => grantStatements('archive_reader')).toThrow(/customers\.name\.first.*does not strip it in SQL/) } finally { customers.withheld.pop() }
    expect(() => grantStatements('archive_reader')).not.toThrow()
  })

  it('names no workspace slug in an abort message', () => {
    const spec = tableSpec('workspace_slugs')
    const row = { slug: 'secret-customer-slug', customer_id: '00000000-0000-4000-8000-000000000001', state: 'sk_live_abcdef', retired_at: null, created_at: '2026-12-01T00:00:00.000000Z' }
    const message = (() => { try { serializeRow(spec, row); return '' } catch (error) { expect(error).toBeInstanceOf(ArchiveAbort); return (error as Error).message } })()
    expect(message).toContain('workspace_slugs.state (pk key not printed)')
    expect(message).not.toContain('secret-customer-slug')
    expect(() => serializeRow(tableSpec('customers'), { id: 'customer-key-1', name: 'sk_live_x' })).toThrow(/pk customer-key-1/)
  })

  /** Runs the command line with stdout and stderr captured. */
  async function cli(argv: string[], env: NodeJS.ProcessEnv = {}) {
    const out: string[] = [], err: string[] = []
    const stdout = vi.spyOn(process.stdout, 'write').mockImplementation(((chunk: string) => { out.push(String(chunk)); return true }) as never)
    const stderr = vi.spyOn(process.stderr, 'write').mockImplementation(((chunk: string) => { err.push(String(chunk)); return true }) as never)
    try { return { code: await runCli(argv, env), stdout: out.join(''), stderr: err.join('') } } finally { stdout.mockRestore(); stderr.mockRestore() }
  }

  it('prints the grants of `grants --role <name>` as SQL only, and exits 2 on a bad name', async () => {
    const ok = await cli(['grants', '--role', 'archive_reader'])
    expect(ok.code).toBe(0)
    expect(ok.stderr).toBe('')
    const lines = ok.stdout.split('\n').filter(Boolean)
    expect(lines.length).toBeGreaterThan(TABLES.length)
    for (const line of lines) expect(line).toMatch(/^GRANT (USAGE|SELECT)\b.*;$/)
    expect(ok.stdout).toBe(`${grantStatements('archive_reader').join('\n')}\n`)
    const bad = await cli(['grants', '--role', 'Bad-Name'])
    expect(bad.code).toBe(2)
    expect(bad.stdout).toBe('')
    expect(bad.stderr).toContain('refused')
    expect((await cli(['grants'])).code).toBe(2)
  })

  it('refuses a relative --out with exit 2 before it connects, and says it in the usage', async () => {
    const relative = await cli(['export', '--out', 'archive-folder'], { BILLING_ARCHIVE_DATABASE_URL: 'postgres://nobody@127.0.0.1:1/none' })
    expect(relative.code).toBe(2)
    expect(relative.stderr).toContain('--out must be an absolute path')
    expect(relative.stderr).toContain('export --out <absolute dir>')
    expect((await cli(['export'])).code).toBe(2)
  })

  it('rejects a malformed --expect and a --scratch without --against', async () => {
    expect((await cli(['verify', '/nowhere', '--expect', 'abc'])).stderr).toContain('--expect needs a data_checksum')
    expect((await cli(['verify', '/nowhere', '--expect-manifest', 'abc'])).stderr).toContain('--expect-manifest needs a sha256')
    expect((await cli(['verify', '/nowhere', '--scratch', '/x'])).stderr).toContain('--scratch only applies to --against')
    expect((await cli(['frobnicate'])).code).toBe(2)
  })

  it('finds the missing invoice numbers across years and up to the last value of the sequence', async () => {
    const dir = await mkdtemp(path.join(os.tmpdir(), 'billing-archive-numbers-'))
    try {
      await mkdir(path.join(dir, 'tables'))
      const invoices = ['NSQ-2026-000001', 'NSQ-2026-000002', 'NSQ-2026-000004', null, 'NSQ-2027-000009', 'NSQ-2027-000010', 'ODD-7'].map(number => JSON.stringify({ number })).join('\n')
      await writeFile(path.join(dir, 'tables', 'invoices.ndjson'), `${invoices}\n`)
      const sequence = (lastValue: string, called: boolean) => writeFile(path.join(dir, 'tables', 'invoice_number_seq.ndjson'), `${JSON.stringify({ last_value: lastValue, is_called: called })}\n`)
      // 3 is missing inside 2026, 5-8 across the year boundary, 11-13 between the highest number and the last value
      await sequence('13', true)
      expect(await invoiceNumbersFromFiles(dir)).toEqual({
        years: { 2026: { count: 3, min: '1', max: '4' }, 2027: { count: 2, min: '9', max: '10' } },
        range: { to: '13', sequence_last_issued: '13' }, missing: { count: 8, ranges: ['3', '5-8', '11-13'], truncated: false }, unparsed: ['ODD-7'],
      })
      // a sequence that was not called yet has issued one less
      await sequence('11', false)
      expect((await invoiceNumbersFromFiles(dir)).missing).toEqual({ count: 5, ranges: ['3', '5-8'], truncated: false })
      // a last value below the highest number changes nothing
      await sequence('2', true)
      expect((await invoiceNumbersFromFiles(dir)).range).toEqual({ to: '10', sequence_last_issued: '2' })
    } finally { await rm(dir, { recursive: true, force: true }) }
  })

  it('caps the list of missing ranges and says so', async () => {
    const dir = await mkdtemp(path.join(os.tmpdir(), 'billing-archive-numbers-'))
    try {
      await mkdir(path.join(dir, 'tables'))
      await writeFile(path.join(dir, 'tables', 'invoices.ndjson'), `${Array.from({ length: 300 }, (_, i) => JSON.stringify({ number: `NSQ-2026-${String(2 * (i + 1)).padStart(6, '0')}` })).join('\n')}\n`)
      await writeFile(path.join(dir, 'tables', 'invoice_number_seq.ndjson'), `${JSON.stringify({ last_value: '600', is_called: true })}\n`)
      const { missing } = await invoiceNumbersFromFiles(dir)
      expect(missing.count).toBe(300)
      expect(missing.ranges).toHaveLength(200)
      expect(missing.truncated).toBe(true)
    } finally { await rm(dir, { recursive: true, force: true }) }
  })

  it('recognises the secret shapes by label only', () => {
    expect(secretShape('sk_live_abc')).toBe('live or test provider key')
    expect(secretShape('call with Bearer abc')).toBe('bearer credential')
    expect(secretShape('eyJhbGciOiJIUzI1NiJ9.payload')).toBe('JWT')
    expect(secretShape(['-----BEGIN', 'PRIVATE', 'KEY-----'].join(' '))).toBe('PEM block')
    const box = Buffer.concat([Buffer.from([5]), Buffer.from('ring1'), Buffer.alloc(12), Buffer.alloc(16), Buffer.from('body')]).toString('base64')
    expect(secretShape(box)).toBe('sealed box')
    expect(secretShape('a'.repeat(64))).toBeNull()
    expect(secretShape('SK_LIVE_abc')).toBe('live or test provider key')
    expect(secretShape('whsec_abc123')).toBe('webhook signing secret')
    expect(secretShape('WHSEC_abc123')).toBe('webhook signing secret')
    expect(secretShape('call with bearer abc')).toBe('bearer credential')
    expect(secretShape('plain customer name')).toBeNull()
  })
})

const suite = hasDatabase ? describe : describe.skip
suite('billing archive coverage proof on the real schema', () => {
  let fx: FixtureDb
  beforeAll(async () => { fx = await createFixtureDb('reg') })
  afterAll(async () => { await fx?.cleanup() })
  const prove = async () => { const snapshot = await Snapshot.open(fx.readerUrl); try { return await proveCoverage(snapshot) } finally { await snapshot.close() } }

  it('matches every table, column and type of every migration', async () => {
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
    const other = SCHEMA_VERSION + 1
    await fx.pool.query('INSERT INTO schema_migrations(version) VALUES($1)', [other])
    try { await expect(prove()).rejects.toThrow(new RegExp(`schema version ${other} is not`)) } finally { await fx.pool.query('DELETE FROM schema_migrations WHERE version = $1', [other]) }
  })

  it('aborts when a table outside the archive points at an archived one', async () => {
    await fx.pool.query('ALTER TABLE received_events ADD COLUMN zz_order uuid REFERENCES orders(id)')
    try { await expect(prove()).rejects.toThrow(/received_events\.zz_order -> orders/) } finally { await fx.pool.query('ALTER TABLE received_events DROP COLUMN zz_order') }
  })

  it('reports the real error of a failed cursor fetch, not the abort of the cursor close that follows it', async () => {
    const snapshot = await Snapshot.open(fx.readerUrl)
    try {
      const drain = async () => { for await (const batch of snapshot.cursor('SELECT 1 / (n - 1) AS v FROM generate_series(1, 5) AS n')) void batch }
      await expect(drain()).rejects.toThrow(/division by zero/)
    } finally { await snapshot.close() }
  })

  it('is an ArchiveAbort, which the CLI reports as a refusal', async () => {
    await fx.pool.query('CREATE TABLE zz_again(id int)')
    try { await expect(prove()).rejects.toBeInstanceOf(ArchiveAbort) } finally { await fx.pool.query('DROP TABLE zz_again') }
  })
})
