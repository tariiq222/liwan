// verify: checks an archive from its own files (offline), and optionally against the live database in a fresh snapshot.
// A failure names a path, a table or a key; it never prints a value.
import { createReadStream } from 'node:fs'
import { mkdir, mkdtemp, readFile, rm, stat } from 'node:fs/promises'
import { createInterface } from 'node:readline'
import path from 'node:path'
import { compareText, keyOf, keysArePrinted, printableKey } from './canonical.js'
import { exportArchive } from './export.js'
import { buildBlocks, indexHtml, indexText } from './index-page.js'
import {
  dataChecksum, hashFile, invoiceNumbersFromFiles, LINE_MISMATCH_KIND, lineMismatchAnomalies, listFiles, MANIFEST_FILE, readJson, readRows, referenceClosure, SUMS_FILE, tableFile, totalsFromFiles,
  type Anomaly, type Manifest,
} from './manifest.js'
import { ARCHIVE_FORMAT, SCHEMA_VERSION, TABLES, tableSpec } from './registry.js'

const CLOSURE_KINDS = new Set(['unresolved_reference', 'excluded_reference'])
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

async function guarded(failures: string[], what: string, work: () => Promise<void>): Promise<void> {
  try { await work() } catch (error) { failures.push(`${what}: could not be checked (${error instanceof SyntaxError ? 'a line is not valid JSON' : error instanceof Error ? error.message : String(error)})`) }
}

/** Parses SHA256SUMS the way `sha256sum -c` reads it: `<hash>  <path>` per line. */
function parseSums(text: string): Record<string, string> | null {
  const sums: Record<string, string> = Object.create(null)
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

/**
 * `expect`: the data_checksum recorded when the archive was made; a manifest that carries another one fails (used after the D4 drop, when there is no live data to compare).
 * `expectManifest`: the sha256 of manifest.json itself, as the export printed it; the checksum above covers every file but the manifest, this one covers the manifest.
 */
export async function verifyArchive(dir: string, options: { expect?: string; expectManifest?: string } = {}): Promise<{ ok: boolean; failures: string[]; manifest: Manifest | null }> {
  const failures: string[] = []
  let manifest: Manifest
  try { manifest = await readJson<Manifest>(path.join(dir, MANIFEST_FILE)) } catch { return { ok: false, failures: [`${MANIFEST_FILE}: missing or not JSON`], manifest: null } }
  if (manifest.format !== ARCHIVE_FORMAT) failures.push(`${MANIFEST_FILE}: format ${manifest.format} is not ${ARCHIVE_FORMAT}`)
  if (manifest.source?.schema_version !== SCHEMA_VERSION) failures.push(`${MANIFEST_FILE}: source.schema_version is not the registry's ${SCHEMA_VERSION}`)
  if (options.expect !== undefined && manifest.data_checksum !== options.expect) failures.push(`${MANIFEST_FILE}: data_checksum is not the expected one`)
  if (options.expectManifest !== undefined && (await hashFile(path.join(dir, MANIFEST_FILE))).sha256 !== options.expectManifest) failures.push(`${MANIFEST_FILE}: sha256 is not the expected one`)

  // Files against SHA256SUMS: every listed file present and unchanged, and no file that is not listed.
  const sums = parseSums(await readFile(path.join(dir, SUMS_FILE), 'utf8').catch(() => ''))
  if (!sums) failures.push(`${SUMS_FILE}: missing or malformed`)
  const present = (await listFiles(dir)).filter(file => file !== MANIFEST_FILE && file !== SUMS_FILE)
  if (sums) {
    for (const file of present) if (!Object.hasOwn(sums, file)) failures.push(`${file}: in the archive but not in ${SUMS_FILE}`)
    for (const [file, expected] of Object.entries(sums)) {
      const actual = await hashFile(path.join(dir, file)).then(h => h.sha256, () => null)
      if (actual === null) failures.push(`${file}: listed in ${SUMS_FILE} but missing`)
      else if (actual !== expected) failures.push(`${file}: sha256 does not match ${SUMS_FILE}`)
    }
    if (!same(sums, manifest.files)) failures.push(`${MANIFEST_FILE}: files differ from ${SUMS_FILE}`)
    if (dataChecksum(sums) !== manifest.data_checksum) failures.push(`${MANIFEST_FILE}: data_checksum does not match ${SUMS_FILE}`)
  }

  const tally = { rows: 0, receipts: 0, receipts_bytes: 0 }
  for (const spec of TABLES) {
    const entry = manifest.tables?.[spec.name]
    const file = tableFile(spec.name)
    if (!entry) { failures.push(`${spec.name}: no entry in ${MANIFEST_FILE}`); continue }
    await guarded(failures, file, async () => {
      const lines = await countLines(path.join(dir, file))
      tally.rows += lines
      if (lines !== entry.archived_rows) failures.push(`${file}: ${lines} lines, the manifest says ${entry.archived_rows}`)
      const excluded = Object.values(entry.excluded_rows).reduce((a, b) => a + b, 0)
      if (spec.kind !== 'sequence' && entry.source_rows !== entry.archived_rows + excluded) failures.push(`${spec.name}: source_rows is not archived_rows plus excluded_rows`)
      if (!same(entry.columns_excluded, spec.withheld)) failures.push(`${spec.name}: columns_excluded differs from the registry's withheld columns`)
      if (sums && sums[file] !== entry.sha256) failures.push(`${file}: the manifest sha256 differs from ${SUMS_FILE}`)
      const wanted = [...spec.columns.map(c => c.name), ...(spec.extra ?? [])]
      for await (const row of readRows(dir, spec.name)) { if (!same(Object.keys(row), wanted)) { failures.push(`${file}: a line (${printableKey(spec, row)}) does not carry the registry's columns`); break } }
    })
  }

  const derived: { lineMismatches: string[] | null } = { lineMismatches: null }
  await guarded(failures, 'control totals', async () => {
    const totals = await totalsFromFiles(dir)
    derived.lineMismatches = totals.invoice_line_mismatches
    for (const key of Object.keys(totals) as (keyof typeof totals)[]) if (!same(totals[key], manifest.control_totals?.[key])) failures.push(`control_totals.${key}: differs from the data files`)
  })
  await guarded(failures, 'references', async () => {
    const found = await referenceClosure(dir, manifest.exclusions ?? [])
    const anomalies = manifest.anomalies ?? []
    if (!same(found.anomalies, anomalies.filter((a: Anomaly) => CLOSURE_KINDS.has(a.kind)))) failures.push('anomalies: the reference closure differs from the manifest')
    if (derived.lineMismatches && !same(lineMismatchAnomalies(derived.lineMismatches), anomalies.filter((a: Anomaly) => a.kind === LINE_MISMATCH_KIND)))
      failures.push(`anomalies: ${LINE_MISMATCH_KIND} differs from the invoice lines in the data files`)
    for (const kind of new Set(anomalies.map((a: Anomaly) => a.kind))) if (!CLOSURE_KINDS.has(kind) && kind !== LINE_MISMATCH_KIND) failures.push(`anomalies: kind ${kind} is not one this tool derives from the data files`)
    if (!same(found.nullReferences, manifest.null_references)) failures.push('null_references: differ from the data files')
  })
  verifyExclusions(manifest, failures)
  await guarded(failures, 'index pages', () => verifyIndexPages(dir, failures))
  await guarded(failures, 'invoice numbers', async () => { if (!same(await invoiceNumbersFromFiles(dir), manifest.invoice_numbers)) failures.push('invoice_numbers: differ from invoices.ndjson') })
  await guarded(failures, 'receipts', () => verifyReceipts(dir, manifest, present, failures, tally))
  verifyTotals(manifest, tally, failures)
  await guarded(failures, 'drafts', async () => {
    for await (const row of readRows(dir, 'invoices')) if (row.status === 'draft') failures.push(`invoices ${row.id}: a draft invoice is in the archive`)
  })
  return { ok: failures.length === 0, failures, manifest }
}

/** The manifest's exclusion records against the per-table figures: each reason's count is the same in both, and the listed ids are as many as the count. */
function verifyExclusions(manifest: Manifest, failures: string[]): void {
  const recorded = new Map<string, number>()
  for (const e of manifest.exclusions ?? []) {
    if (e.ids && e.ids.length !== e.count) failures.push(`exclusions: ${e.table} ${e.reason} lists ${e.ids.length} ids for a count of ${e.count}`)
    if (e.reason === 'content_deleted') continue
    recorded.set(`${e.table}.${e.reason}`, e.count)
    if (manifest.tables?.[e.table]?.excluded_rows?.[e.reason] !== e.count) failures.push(`exclusions: ${e.table} ${e.reason} count differs from tables.${e.table}.excluded_rows`)
  }
  for (const [table, entry] of Object.entries(manifest.tables ?? {}))
    for (const reason of Object.keys(entry.excluded_rows ?? {})) if (!recorded.has(`${table}.${reason}`)) failures.push(`exclusions: ${table} ${reason} is in excluded_rows but has no exclusion record`)
}

/** index.txt and index.html are rebuilt from the archived tables and must match the files byte for byte: a changed total on the pages cannot hide behind consistent sums. */
async function verifyIndexPages(dir: string, failures: string[]): Promise<void> {
  const blocks = await buildBlocks(dir)
  for (const [file, expected] of [['index.txt', indexText(blocks)], ['index.html', indexHtml(blocks)]] as const) {
    const actual = await readFile(path.join(dir, file), 'utf8').catch(() => null)
    if (actual !== null && actual !== expected) failures.push(`${file}: differs from the page rebuilt from the data files`)
  }
}

type Tally = { rows: number; receipts: number; receipts_bytes: number }

/** manifest.totals against the line counts of the tables and the receipt files as they are on disk. */
function verifyTotals(manifest: Manifest, tally: Tally, failures: string[]): void {
  const expected = { tables: TABLES.length, ...tally }
  for (const key of Object.keys(expected) as (keyof typeof expected)[]) if (manifest.totals?.[key] !== expected[key]) failures.push(`totals.${key}: differs from the data files`)
}

async function verifyReceipts(dir: string, manifest: Manifest, present: string[], failures: string[], tally: Tally): Promise<void> {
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
    tally.receipts++; tally.receipts_bytes += bytes
    if (sha256 !== row.sha256) failures.push(`${row.file}: the file does not match the sha256 of payment_receipts ${row.id}`)
    if (bytes !== row.size_bytes) failures.push(`${row.file}: ${bytes} bytes, payment_receipts ${row.id} says ${row.size_bytes}`)
  }
  for (const file of present) if (file.startsWith('receipts/') && !referenced.has(file)) failures.push(`${file}: no payment_receipts row names this file`)
  const recorded = manifest.exclusions?.find(e => e.table === 'payment_receipts' && e.reason === 'content_deleted')?.count ?? 0
  if (recorded !== deleted) failures.push('exclusions: content_deleted differs from payment_receipts.ndjson')
}

/** The archived lines of a table by key. A line that is not JSON is named by file and line number only, never by its text. */
async function keyedLines(dir: string, table: string): Promise<Map<string, string>> {
  const spec = tableSpec(table)
  const file = tableFile(table)
  const map = new Map<string, string>()
  let number = 0
  for await (const line of createInterface({ input: createReadStream(path.join(dir, file), 'utf8'), crlfDelay: Infinity })) {
    number++
    if (!line) continue
    let row: Record<string, string | null>
    try { row = JSON.parse(line) } catch { throw new Error(`${file}: line ${number} is not valid JSON`) }
    map.set(keyOf(spec, row), line)
  }
  return map
}

const MAX_NAMED = 50
const list = (ids: string[]) => `${ids.slice(0, MAX_NAMED).join(', ')}${ids.length > MAX_NAMED ? ` and ${ids.length - MAX_NAMED} more` : ''}`
/** Workspace slugs are customers' chosen names: the report counts them and names none. */
const named = (table: string, ids: string[]) => (keysArePrinted(table) ? list(ids) : 'keys not printed')

/**
 * Exports the live database in a fresh snapshot and reports every difference from the archive: rows by table and key, receipt files, and the
 * archive's own claims (data checksum, row counts, exclusions, redactions) against what the live export says.
 * The live export is written to a folder that exists only for this call: `scratch` (created owner-only) or, by default, a hidden folder next to the
 * archive. It is always removed; os.tmpdir() is never used, because the live export holds receipts and bank references.
 */
export async function verifyAgainstLive(dir: string, url: string, options: { scratch?: string } = {}): Promise<string[]> {
  const parent = path.resolve(options.scratch ?? path.dirname(path.resolve(dir)))
  await mkdir(parent, { recursive: true, mode: 0o700 })
  const scratch = await mkdtemp(path.join(parent, '.billing-archive-against-'))
  const differences: string[] = []
  try {
    const live = await exportArchive({ url, out: path.join(scratch, 'live') })
    const archived = await readJson<Manifest>(path.join(dir, MANIFEST_FILE))
    if (archived.source.schema_version !== live.manifest.source.schema_version) differences.push(`schema version: archive ${archived.source.schema_version}, live ${live.manifest.source.schema_version}`)
    if (archived.data_checksum !== live.manifest.data_checksum) differences.push('data_checksum: the archive and the live export differ')
    for (const spec of TABLES) {
      const before = await keyedLines(dir, spec.name), after = await keyedLines(live.dir, spec.name)
      const gone = [...before.keys()].filter(k => !after.has(k)).sort(compareText)
      const added = [...after.keys()].filter(k => !before.has(k)).sort(compareText)
      const changed = [...before.keys()].filter(k => after.has(k) && after.get(k) !== before.get(k)).sort(compareText)
      if (gone.length) differences.push(`${spec.name}: ${gone.length} row(s) in the archive but not in the database: ${named(spec.name, gone)}`)
      if (added.length) differences.push(`${spec.name}: ${added.length} row(s) in the database but not in the archive: ${named(spec.name, added)}`)
      if (changed.length) differences.push(`${spec.name}: ${changed.length} row(s) changed since the archive: ${named(spec.name, changed)}`)
      const a = archived.tables?.[spec.name], l = live.manifest.tables[spec.name]!
      if (!a || a.source_rows !== l.source_rows || a.archived_rows !== l.archived_rows || !same(a.excluded_rows, l.excluded_rows)) differences.push(`${spec.name}: the manifest's source, archived and excluded row counts differ from the live export`)
    }
    if (!same(archived.anomalies, live.manifest.anomalies)) differences.push('anomalies: the manifest differs from the live export')
    if (!same(archived.null_references, live.manifest.null_references)) differences.push('null_references: the manifest differs from the live export')
    if (!same(archived.totals, live.manifest.totals)) differences.push('totals: the manifest differs from the live export')
    if (!same(archived.exclusions, live.manifest.exclusions)) differences.push('exclusions: the manifest differs from the live export')
    if (!same(archived.redactions, live.manifest.redactions)) differences.push('redactions: the manifest differs from the live export')
    for (const file of new Set([...Object.keys(archived.files), ...Object.keys(live.manifest.files)])) {
      if (!file.startsWith('receipts/')) continue
      if (archived.files[file] !== live.manifest.files[file]) differences.push(`${file}: ${archived.files[file] ? (live.manifest.files[file] ? 'differs in the database' : 'not in the database') : 'only in the database'}`)
    }
  } finally { await rm(scratch, { recursive: true, force: true }) }
  return differences
}
