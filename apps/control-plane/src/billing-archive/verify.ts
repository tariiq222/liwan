// verify: checks an archive from its own files (offline), and optionally against the live database in a fresh snapshot.
// A failure names a path, a table or a key; it never prints a value.
import { createReadStream } from 'node:fs'
import { mkdtemp, readFile, rm, stat } from 'node:fs/promises'
import { createInterface } from 'node:readline'
import os from 'node:os'
import path from 'node:path'
import { compareText, keyOf } from './canonical.js'
import { exportArchive } from './export.js'
import {
  closureAnomalies, dataChecksum, hashFile, invoiceNumbersFromFiles, listFiles, MANIFEST_FILE, readJson, readRows, SUMS_FILE, tableFile, totalsFromFiles,
  type Anomaly, type Manifest,
} from './manifest.js'
import { ARCHIVE_FORMAT, TABLES } from './registry.js'

const CLOSURE_KINDS = new Set(['null_reference', 'unresolved_reference', 'excluded_reference'])
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

async function guarded(failures: string[], what: string, work: () => Promise<void>): Promise<void> {
  try { await work() } catch (error) { failures.push(`${what}: could not be checked (${error instanceof SyntaxError ? 'a line is not valid JSON' : error instanceof Error ? error.message : String(error)})`) }
}

/** Parses SHA256SUMS the way `sha256sum -c` reads it: `<hash>  <path>` per line. */
function parseSums(text: string): Record<string, string> | null {
  const sums: Record<string, string> = {}
  for (const line of text.split('\n')) {
    if (!line) continue
    const match = /^([0-9a-f]{64}) {2}(\S.*)$/.exec(line)
    if (!match) return null
    sums[match[2]!] = match[1]!
  }
  return sums
}

async function countLines(file: string): Promise<number> {
  let count = 0
  for await (const line of createInterface({ input: createReadStream(file, 'utf8'), crlfDelay: Infinity })) if (line) count++
  return count
}

export async function verifyArchive(dir: string): Promise<{ ok: boolean; failures: string[]; manifest: Manifest | null }> {
  const failures: string[] = []
  let manifest: Manifest
  try { manifest = await readJson<Manifest>(path.join(dir, MANIFEST_FILE)) } catch { return { ok: false, failures: [`${MANIFEST_FILE}: missing or not JSON`], manifest: null } }
  if (manifest.format !== ARCHIVE_FORMAT) failures.push(`${MANIFEST_FILE}: format ${manifest.format} is not ${ARCHIVE_FORMAT}`)

  // Files against SHA256SUMS: every listed file present and unchanged, and no file that is not listed.
  const sums = parseSums(await readFile(path.join(dir, SUMS_FILE), 'utf8').catch(() => ''))
  if (!sums) failures.push(`${SUMS_FILE}: missing or malformed`)
  const present = (await listFiles(dir)).filter(file => file !== MANIFEST_FILE && file !== SUMS_FILE)
  if (sums) {
    for (const file of present) if (!(file in sums)) failures.push(`${file}: in the archive but not in ${SUMS_FILE}`)
    for (const [file, expected] of Object.entries(sums)) {
      const actual = await hashFile(path.join(dir, file)).then(h => h.sha256, () => null)
      if (actual === null) failures.push(`${file}: listed in ${SUMS_FILE} but missing`)
      else if (actual !== expected) failures.push(`${file}: sha256 does not match ${SUMS_FILE}`)
    }
    if (!same(sums, manifest.files)) failures.push(`${MANIFEST_FILE}: files differ from ${SUMS_FILE}`)
    if (dataChecksum(sums) !== manifest.data_checksum) failures.push(`${MANIFEST_FILE}: data_checksum does not match ${SUMS_FILE}`)
  }

  for (const spec of TABLES) {
    const entry = manifest.tables?.[spec.name]
    const file = tableFile(spec.name)
    if (!entry) { failures.push(`${spec.name}: no entry in ${MANIFEST_FILE}`); continue }
    await guarded(failures, file, async () => {
      const lines = await countLines(path.join(dir, file))
      if (lines !== entry.archived_rows) failures.push(`${file}: ${lines} lines, the manifest says ${entry.archived_rows}`)
      const excluded = Object.values(entry.excluded_rows).reduce((a, b) => a + b, 0)
      if (spec.kind !== 'sequence' && entry.source_rows !== entry.archived_rows + excluded) failures.push(`${spec.name}: source_rows is not archived_rows plus excluded_rows`)
      if (sums && sums[file] !== entry.sha256) failures.push(`${file}: the manifest sha256 differs from ${SUMS_FILE}`)
      const wanted = [...spec.columns.map(c => c.name), ...(spec.extra ?? [])]
      for await (const row of readRows(dir, spec.name)) { if (!same(Object.keys(row), wanted)) { failures.push(`${file}: a line (${keyOf(spec, row)}) does not carry the registry's columns`); break } }
    })
  }

  await guarded(failures, 'control totals', async () => {
    const totals = await totalsFromFiles(dir)
    for (const key of Object.keys(totals) as (keyof typeof totals)[]) if (!same(totals[key], manifest.control_totals?.[key])) failures.push(`control_totals.${key}: differs from the data files`)
  })
  await guarded(failures, 'references', async () => {
    const found = await closureAnomalies(dir, manifest.exclusions ?? [])
    const recorded = (manifest.anomalies ?? []).filter((a: Anomaly) => CLOSURE_KINDS.has(a.kind))
    if (!same(found, recorded)) failures.push('anomalies: the reference closure differs from the manifest')
  })
  await guarded(failures, 'invoice numbers', async () => { if (!same(await invoiceNumbersFromFiles(dir), manifest.invoice_numbers)) failures.push('invoice_numbers: differ from invoices.ndjson') })
  await guarded(failures, 'receipts', () => verifyReceipts(dir, manifest, present, failures))
  await guarded(failures, 'drafts', async () => {
    for await (const row of readRows(dir, 'invoices')) if (row.status === 'draft') failures.push(`invoices ${row.id}: a draft invoice is in the archive`)
  })
  return { ok: failures.length === 0, failures, manifest }
}

async function verifyReceipts(dir: string, manifest: Manifest, present: string[], failures: string[]): Promise<void> {
  const referenced = new Set<string>()
  let deleted = 0
  for await (const row of readRows(dir, 'payment_receipts')) {
    if (row.file === null) {
      deleted++
      if (row.content_deleted_at === null) failures.push(`payment_receipts ${row.id}: no file and no content_deleted_at`)
      continue
    }
    referenced.add(row.file)
    const info = await stat(path.join(dir, row.file)).catch(() => null)
    if (!info) { failures.push(`${row.file}: receipt file missing`); continue }
    const { sha256, bytes } = await hashFile(path.join(dir, row.file))
    if (sha256 !== row.sha256) failures.push(`${row.file}: the file does not match the sha256 of payment_receipts ${row.id}`)
    if (bytes !== row.size_bytes) failures.push(`${row.file}: ${bytes} bytes, payment_receipts ${row.id} says ${row.size_bytes}`)
  }
  for (const file of present) if (file.startsWith('receipts/') && !referenced.has(file)) failures.push(`${file}: no payment_receipts row names this file`)
  const recorded = manifest.exclusions?.find(e => e.table === 'payment_receipts' && e.reason === 'content_deleted')?.count ?? 0
  if (recorded !== deleted) failures.push('exclusions: content_deleted differs from payment_receipts.ndjson')
}

async function keyedLines(dir: string, table: string): Promise<Map<string, string>> {
  const spec = TABLES.find(t => t.name === table)!
  const map = new Map<string, string>()
  for await (const line of createInterface({ input: createReadStream(path.join(dir, tableFile(table)), 'utf8'), crlfDelay: Infinity })) if (line) map.set(keyOf(spec, JSON.parse(line)), line)
  return map
}

const MAX_NAMED = 50
const list = (ids: string[]) => `${ids.slice(0, MAX_NAMED).join(', ')}${ids.length > MAX_NAMED ? ` and ${ids.length - MAX_NAMED} more` : ''}`

/** Exports the live database in a fresh snapshot and reports every table and key that differs from the archive. */
export async function verifyAgainstLive(dir: string, url: string): Promise<string[]> {
  const scratch = await mkdtemp(path.join(os.tmpdir(), 'billing-archive-against-'))
  const differences: string[] = []
  try {
    const live = await exportArchive({ url, out: path.join(scratch, 'live') })
    const archived = await readJson<Manifest>(path.join(dir, MANIFEST_FILE))
    if (archived.source.schema_version !== live.manifest.source.schema_version) differences.push(`schema version: archive ${archived.source.schema_version}, live ${live.manifest.source.schema_version}`)
    for (const spec of TABLES) {
      const before = await keyedLines(dir, spec.name), after = await keyedLines(live.dir, spec.name)
      const gone = [...before.keys()].filter(k => !after.has(k)).sort(compareText)
      const added = [...after.keys()].filter(k => !before.has(k)).sort(compareText)
      const changed = [...before.keys()].filter(k => after.has(k) && after.get(k) !== before.get(k)).sort(compareText)
      if (gone.length) differences.push(`${spec.name}: ${gone.length} row(s) in the archive but not in the database: ${list(gone)}`)
      if (added.length) differences.push(`${spec.name}: ${added.length} row(s) in the database but not in the archive: ${list(added)}`)
      if (changed.length) differences.push(`${spec.name}: ${changed.length} row(s) changed since the archive: ${list(changed)}`)
    }
    for (const file of new Set([...Object.keys(archived.files), ...Object.keys(live.manifest.files)])) {
      if (!file.startsWith('receipts/')) continue
      if (archived.files[file] !== live.manifest.files[file]) differences.push(`${file}: ${archived.files[file] ? (live.manifest.files[file] ? 'differs in the database' : 'not in the database') : 'only in the database'}`)
    }
  } finally { await rm(scratch, { recursive: true, force: true }) }
  return differences
}
