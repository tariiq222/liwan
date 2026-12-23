import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { cp, mkdtemp, readdir, readFile, rm, stat, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { Client } from 'pg'
import { exportArchive } from '../billing-archive/export.js'
import { dataChecksum, hashFile, listFiles, MANIFEST_FILE, referenceClosure, SUMS_FILE, sumsText } from '../billing-archive/manifest.js'
import { SCHEMA_VERSION } from '../billing-archive/registry.js'
import { verifyAgainstLive, verifyArchive } from '../billing-archive/verify.js'
import { createFixtureDb, hasDatabase, ID, type FixtureDb } from './billing-archive-fixtures.js'

vi.setConfig({ testTimeout: 60_000 })

const suite = hasDatabase ? describe : describe.skip
suite('billing archive verify', () => {
  let fx: FixtureDb
  let scratch: string
  let archive: string
  let counter = 0
  /** A copy of the good archive to damage. */
  const copy = async () => { const dir = path.join(scratch, `copy-${++counter}`); await cp(archive, dir, { recursive: true }); return dir }
  /** Rewrites SHA256SUMS, manifest.files, the table hashes and data_checksum to match the files as they are now: an edit that covers its tracks. */
  const reseal = async (dir: string) => {
    const files: Record<string, string> = {}
    for (const file of await listFiles(dir)) if (file !== MANIFEST_FILE && file !== SUMS_FILE) files[file] = (await hashFile(path.join(dir, file))).sha256
    await writeFile(path.join(dir, SUMS_FILE), sumsText(files))
    const manifest = JSON.parse(await readFile(path.join(dir, MANIFEST_FILE), 'utf8'))
    manifest.files = files
    manifest.data_checksum = dataChecksum(files)
    for (const entry of Object.values<any>(manifest.tables)) entry.sha256 = files[entry.file]
    await writeFile(path.join(dir, MANIFEST_FILE), JSON.stringify(manifest))
  }
  const editManifest = async (dir: string, edit: (manifest: any) => void) => {
    const manifest = JSON.parse(await readFile(path.join(dir, MANIFEST_FILE), 'utf8'))
    edit(manifest)
    await writeFile(path.join(dir, MANIFEST_FILE), JSON.stringify(manifest))
  }
  const failuresOf = async (dir: string) => (await verifyArchive(dir)).failures.join('\n')

  beforeAll(async () => {
    fx = await createFixtureDb('ver')
    scratch = await mkdtemp(path.join(os.tmpdir(), 'billing-archive-verify-'))
    archive = (await exportArchive({ url: fx.readerUrl, out: path.join(scratch, 'good') })).dir
  })
  afterAll(async () => { await fx?.cleanup(); if (scratch) await rm(scratch, { recursive: true, force: true }) })

  it('passes an archive nobody touched', async () => {
    expect((await verifyArchive(archive)).failures).toEqual([])
  })

  it('fails when one data line is deleted, naming the file and the count', async () => {
    const dir = await copy()
    const file = path.join(dir, 'tables', 'invoice_lines.ndjson')
    const rest = (await readFile(file, 'utf8')).split('\n').filter(Boolean).slice(1)
    await writeFile(file, `${rest.join('\n')}\n`)
    const failures = await failuresOf(dir)
    expect(failures).toContain('tables/invoice_lines.ndjson: sha256 does not match SHA256SUMS')
    expect(failures).toContain('tables/invoice_lines.ndjson: 8 lines, the manifest says 9')
    expect(failures).toContain('control_totals.invoice_line_mismatches')
  })

  it('fails when one byte of a data file changes', async () => {
    const dir = await copy()
    const file = path.join(dir, 'tables', 'customers.ndjson')
    const text = await readFile(file, 'utf8')
    await writeFile(file, text.replace('Fixture Customer Co', 'Fixture Customer Cp'))
    expect(await failuresOf(dir)).toContain('tables/customers.ndjson: sha256 does not match SHA256SUMS')
  })

  it('fails when one byte of a receipt changes', async () => {
    const dir = await copy()
    const file = path.join(dir, 'receipts', `${ID.receipt}.pdf`)
    const bytes = await readFile(file)
    bytes[bytes.length - 1] ^= 1
    await writeFile(file, bytes)
    const failures = await failuresOf(dir)
    expect(failures).toContain(`receipts/${ID.receipt}.pdf: sha256 does not match SHA256SUMS`)
    expect(failures).toContain(`receipts/${ID.receipt}.pdf: the file does not match the sha256 of payment_receipts ${ID.receipt}`)
  })

  it('checks each receipt against the digest of its own row, not only against the sums', async () => {
    const dir = await copy()
    const file = path.join(dir, 'receipts', `${ID.receipt}.pdf`)
    await writeFile(file, Buffer.from('%PDF-1.4 substituted receipt'))
    const failures = await failuresOf(dir)
    expect(failures).toContain(`receipts/${ID.receipt}.pdf: the file does not match the sha256 of payment_receipts ${ID.receipt}`)
  })

  it('fails on a file nobody listed and on a missing file', async () => {
    const dir = await copy()
    await writeFile(path.join(dir, 'extra.txt'), 'x')
    await rm(path.join(dir, 'index.txt'))
    const failures = await failuresOf(dir)
    expect(failures).toContain('extra.txt: in the archive but not in SHA256SUMS')
    expect(failures).toContain('index.txt: listed in SHA256SUMS but missing')
  })

  it('fails when the manifest no longer agrees with the data', async () => {
    const dir = await copy()
    const manifest = JSON.parse(await readFile(path.join(dir, 'manifest.json'), 'utf8'))
    manifest.control_totals.invoices[0].total_minor = '1'
    manifest.tables.orders.archived_rows += 1
    await writeFile(path.join(dir, 'manifest.json'), JSON.stringify(manifest))
    const failures = await failuresOf(dir)
    expect(failures).toContain('control_totals.invoices: differs from the data files')
    expect(failures).toContain('tables/orders.ndjson: 3 lines, the manifest says 4')
  })

  it('rebuilds index.html and index.txt from the tables, so a changed total on a page fails even when the sums are rewritten to match', async () => {
    const dir = await copy()
    const html = await readFile(path.join(dir, 'index.html'), 'utf8')
    expect(html).toContain('103.50 SAR')
    await writeFile(path.join(dir, 'index.html'), html.replace('103.50 SAR', '1.50 SAR'))
    await reseal(dir)
    const failures = await failuresOf(dir)
    expect(failures).toBe('index.html: differs from the page rebuilt from the data files')
    const text = await readFile(path.join(dir, 'index.txt'), 'utf8')
    await writeFile(path.join(dir, 'index.txt'), text.replace('103.50 SAR', '1.50 SAR'))
    await reseal(dir)
    expect(await failuresOf(dir)).toContain('index.txt: differs from the page rebuilt from the data files')
  })

  it('cross-checks the exclusion records against excluded_rows and the listed ids', async () => {
    const dir = await copy()
    await editManifest(dir, manifest => { manifest.exclusions.find((e: any) => e.table === 'invoices').count = 2 })
    const failures = await failuresOf(dir)
    expect(failures).toContain('exclusions: invoices draft_invoice lists 1 ids for a count of 2')
    expect(failures).toContain('exclusions: invoices draft_invoice count differs from tables.invoices.excluded_rows')
    const other = await copy()
    await editManifest(other, manifest => { manifest.exclusions = manifest.exclusions.filter((e: any) => e.table !== 'invoice_lines') })
    expect(await failuresOf(other)).toContain('exclusions: invoice_lines draft_invoice is in excluded_rows but has no exclusion record')
  })

  it('--expect fails when the manifest carries another data_checksum', async () => {
    const manifest = JSON.parse(await readFile(path.join(archive, MANIFEST_FILE), 'utf8'))
    expect((await verifyArchive(archive, { expect: manifest.data_checksum })).failures).toEqual([])
    expect((await verifyArchive(archive, { expect: 'a'.repeat(64) })).failures).toEqual(['manifest.json: data_checksum is not the expected one'])
  })

  it('fails a stray root file named like an Object.prototype member as unlisted', async () => {
    const dir = await copy()
    for (const name of ['constructor', 'toString', 'valueOf']) await writeFile(path.join(dir, name), 'x')
    const failures = await failuresOf(dir)
    for (const name of ['constructor', 'toString', 'valueOf']) expect(failures).toContain(`${name}: in the archive but not in SHA256SUMS`)
  })

  it('--expect-manifest fails when the sha256 of manifest.json is another one, also after the manifest was edited', async () => {
    const sha = (await hashFile(path.join(archive, MANIFEST_FILE))).sha256
    expect((await verifyArchive(archive, { expectManifest: sha })).failures).toEqual([])
    expect((await verifyArchive(archive, { expectManifest: 'a'.repeat(64) })).failures).toEqual(['manifest.json: sha256 is not the expected one'])
    const dir = await copy()
    await editManifest(dir, manifest => { manifest.source.label = 'edited' })
    expect((await verifyArchive(dir, { expectManifest: sha })).failures).toEqual(['manifest.json: sha256 is not the expected one'])
  })

  it('recounts manifest.totals from the tables and the receipt files', async () => {
    const dir = await copy()
    await editManifest(dir, manifest => { manifest.totals.receipts_bytes += 1; manifest.totals.receipts += 1; manifest.totals.tables += 1 })
    const failures = await failuresOf(dir)
    for (const key of ['receipts_bytes', 'receipts', 'tables']) expect(failures).toContain(`totals.${key}: differs from the data files`)
    expect(failures).not.toContain('totals.rows')
  })

  it('fails when a line is removed and the table entry, the sums and the manifest are all resealed to match but totals.rows is not', async () => {
    const dir = await copy()
    const file = path.join(dir, 'tables', 'workspace_slugs.ndjson')
    await writeFile(file, '')
    await reseal(dir)
    await editManifest(dir, manifest => { manifest.tables.workspace_slugs.archived_rows = 0; manifest.tables.workspace_slugs.source_rows = 0 })
    const failures = await failuresOf(dir)
    expect(failures).toContain('totals.rows: differs from the data files')
    expect(failures).not.toContain('lines, the manifest says')
  })

  it('checks columns_excluded against the registry and source.schema_version against the registry', async () => {
    const dir = await copy()
    await editManifest(dir, manifest => { manifest.tables.payment_methods.columns_excluded = []; manifest.source.schema_version = 97 })
    const failures = await failuresOf(dir)
    expect(failures).toContain("payment_methods: columns_excluded differs from the registry's withheld columns")
    expect(failures).toContain(`manifest.json: source.schema_version is not the registry's ${SCHEMA_VERSION}`)
  })

  it('recomputes the anomalies from the data files: an entry deleted from the manifest fails, and so does one added', async () => {
    const dir = await copy()
    const file = path.join(dir, 'tables', 'payment_events.ndjson')
    const dangling = '00000000-0000-4000-8000-0000000fffff'
    await writeFile(file, (await readFile(file, 'utf8')).replace(`"attempt_id":"${ID.attemptLive}"`, `"attempt_id":"${dangling}"`))
    await reseal(dir)
    const manifest = JSON.parse(await readFile(path.join(dir, MANIFEST_FILE), 'utf8'))
    const found = await referenceClosure(dir, manifest.exclusions)
    expect(found.anomalies).toHaveLength(1)
    await editManifest(dir, m => { m.anomalies = found.anomalies })
    expect(await failuresOf(dir)).toBe('')
    await editManifest(dir, m => { m.anomalies = [] })
    expect(await failuresOf(dir)).toBe('anomalies: the reference closure differs from the manifest')
    await editManifest(dir, m => { m.anomalies = [...found.anomalies, { kind: 'made_up', table: 'orders', column: 'id', count: 1 }] })
    expect(await failuresOf(dir)).toContain('anomalies: kind made_up is not one this tool derives from the data files')
  })

  it('requires the invoice_lines_do_not_add_up anomaly to equal the mismatches the invoice lines give', async () => {
    const dir = await copy()
    const file = path.join(dir, 'tables', 'invoice_lines.ndjson')
    const text = await readFile(file, 'utf8')
    expect(text).toContain('"amount_minor":"10000"')
    await writeFile(file, text.replace('"amount_minor":"10000"', '"amount_minor":"10001"'))
    await reseal(dir)
    await editManifest(dir, manifest => { manifest.control_totals.invoice_line_mismatches = [ID.invoicePaid] })
    expect(await failuresOf(dir)).toContain('anomalies: invoice_lines_do_not_add_up differs from the invoice lines in the data files')
    await editManifest(dir, manifest => { manifest.anomalies = [{ kind: 'invoice_lines_do_not_add_up', table: 'invoices', column: 'subtotal_minor', count: 1, sample_ids: [ID.invoicePaid] }] })
    expect(await failuresOf(dir)).not.toContain('invoice_lines_do_not_add_up')
  })

  it('prints no workspace slug when a line of workspace_slugs is damaged', async () => {
    const dir = await copy()
    const file = path.join(dir, 'tables', 'workspace_slugs.ndjson')
    const text = await readFile(file, 'utf8')
    expect(text).toContain('fixture-co')
    await writeFile(file, text.replace('"state":"active",', ''))
    const failures = await failuresOf(dir)
    expect(failures).toContain("tables/workspace_slugs.ndjson: a line (key not printed) does not carry the registry's columns")
    expect(failures).not.toContain('fixture-co')
  })

  it('--against compares the anomalies, null references and totals of the manifest with the live export', async () => {
    const dir = await copy()
    await editManifest(dir, manifest => { manifest.anomalies = [{ kind: 'made_up', table: 'orders', column: 'id', count: 1 }]; manifest.null_references = {}; manifest.totals.rows += 1 })
    const differences = (await verifyAgainstLive(dir, fx.readerUrl)).join('\n')
    for (const what of ['anomalies', 'null_references', 'totals']) expect(differences).toContain(`${what}: the manifest differs from the live export`)
  })

  it('--against fails an archive whose source counts and exclusions were edited to stay consistent offline', async () => {
    const dir = await copy()
    await editManifest(dir, manifest => {
      manifest.tables.invoices.source_rows += 1
      manifest.tables.invoices.excluded_rows.draft_invoice += 1
      const record = manifest.exclusions.find((e: any) => e.table === 'invoices')
      record.count += 1
      record.ids.push('00000000-0000-4000-8000-0000000abcde')
    })
    expect(await failuresOf(dir)).toBe('')
    const differences = (await verifyAgainstLive(dir, fx.readerUrl)).join('\n')
    expect(differences).toContain("invoices: the manifest's source, archived and excluded row counts differ from the live export")
    expect(differences).toContain('exclusions: the manifest differs from the live export')
  })

  it('--against writes its live export next to the archive or into --scratch, owner only, and leaves nothing behind', async () => {
    const before = (await readdir(scratch)).sort()
    expect(await verifyAgainstLive(archive, fx.readerUrl)).toEqual([])
    expect((await readdir(scratch)).sort()).toEqual(before)
    const work = path.join(scratch, 'nested', 'work')
    expect(await verifyAgainstLive(archive, fx.readerUrl, { scratch: work })).toEqual([])
    expect(await readdir(work)).toEqual([])
    expect((await stat(work)).mode & 0o777).toBe(0o700)
  })

  it('--against names a damaged line by file and line number, never by its text', async () => {
    const dir = await copy()
    const file = path.join(dir, 'tables', 'customers.ndjson')
    const rows = (await readFile(file, 'utf8')).split('\n')
    rows[1] = 'FRAGMENT-OF-A-VALUE {not json'
    await writeFile(file, rows.join('\n'))
    const error = await verifyAgainstLive(dir, fx.readerUrl).catch(e => e as Error)
    expect((error as Error).message).toBe('tables/customers.ndjson: line 2 is not valid JSON')
    expect(await failuresOf(dir)).not.toContain('FRAGMENT')
  })

  it('--against counts workspace slugs and prints none of them', async () => {
    const dir = await copy()
    await writeFile(path.join(dir, 'tables', 'workspace_slugs.ndjson'), '')
    const differences = (await verifyAgainstLive(dir, fx.readerUrl)).filter(line => line.startsWith('workspace_slugs:'))
    expect(differences).toEqual(['workspace_slugs: 1 row(s) in the database but not in the archive: keys not printed'])
  })

  it('--against names an invoice deleted from the source after the export', async () => {
    const c = new Client({ connectionString: fx.url })
    await c.connect()
    await c.query("SET session_replication_role = 'replica'")
    try {
      expect(await verifyAgainstLive(archive, fx.readerUrl)).toEqual([])
      const before = (await c.query('SELECT to_jsonb(i) AS row FROM invoices i WHERE id = $1', [ID.invoiceBig])).rows[0].row
      await c.query('DELETE FROM invoices WHERE id = $1', [ID.invoiceBig])
      const differences = (await verifyAgainstLive(archive, fx.readerUrl)).join('\n')
      expect(differences).toContain(`invoices: 1 row(s) in the archive but not in the database: ${ID.invoiceBig}`)
      expect(differences).toContain('data_checksum: the archive and the live export differ')
      await c.query('INSERT INTO invoices SELECT * FROM jsonb_populate_record(NULL::invoices, $1::jsonb)', [JSON.stringify(before)])
    } finally { await c.end() }
  })
})
