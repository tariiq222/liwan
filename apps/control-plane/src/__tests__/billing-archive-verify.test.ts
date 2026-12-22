import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { cp, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { Client } from 'pg'
import { exportArchive } from '../billing-archive/export.js'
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
      await c.query('INSERT INTO invoices SELECT * FROM jsonb_populate_record(NULL::invoices, $1::jsonb)', [JSON.stringify(before)])
    } finally { await c.end() }
  })
})
