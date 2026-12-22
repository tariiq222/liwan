// The export: one read-only snapshot, every registry table written as canonical NDJSON, receipts as files, then the pages,
// the manifest and the checksums. Nothing is renamed into place until every proof has passed.
import { createHash } from 'node:crypto'
import { chmod, mkdir, open, rename, rm, stat, writeFile, type FileHandle } from 'node:fs/promises'
import path from 'node:path'
import { ArchiveAbort, compareText, jsonString, selectExpression, serializeRow, sha256Hex } from './canonical.js'
import { buildBlocks, indexHtml, indexText, README_TEXT } from './index-page.js'
import {
  closureAnomalies, dataChecksum, groupsFromSql, GROUP_SPECS, invoiceNumbersFromFiles, listFiles, MANIFEST_FILE, schemaDocument, SUMS_FILE, sumsText, tableFile, totalsFromFiles,
  type Anomaly, type ControlTotals, type ExclusionRecord, type GroupName, type Manifest, type Redaction, type TableEntry,
} from './manifest.js'
import { ARCHIVE_FORMAT, AUDIT_METADATA_DROPPED_SQL, BILLING_ACTION_PREFIXES, BILLING_ACTIONS, SCHEMA_VERSION, TABLES, TOOL_VERSION, type TableSpec } from './registry.js'
import { proveCoverage, proveReadable, Snapshot, sourceFacts, needsOf, type QueryHook } from './snapshot.js'

export type ExportOptions = { url: string; out: string; label?: string | null; hook?: QueryHook }
export type ExportResult = { dir: string; manifest: Manifest }

const EXTENSIONS: Record<string, string> = { 'application/pdf': 'pdf', 'image/jpeg': 'jpg', 'image/png': 'png' }
const ident = (name: string) => `"${name}"`

/** The SQL predicate of the rows an archive table keeps: none of its exclusions apply. */
export function archivedWhere(spec: TableSpec): string {
  return spec.exclusions?.length ? `NOT (${spec.exclusions.map(e => `COALESCE((${e.where}), false)`).join(' OR ')})` : 'true'
}
/** Names the first exclusion that applies, or NULL: a row is counted under one reason only. */
const reasonCase = (spec: TableSpec) => `CASE ${spec.exclusions!.map(e => `WHEN COALESCE((${e.where}), false) THEN '${e.reason}'`).join(' ')} END`
const keyExpression = (spec: TableSpec) => `concat_ws('/', ${spec.key.map(k => `${ident(k)}::text`).join(', ')})`

function orderBy(spec: TableSpec): string {
  return spec.key.map(k => (spec.columns.find(c => c.name === k)!.type === 'text' ? `${ident(k)} COLLATE "C"` : ident(k))).join(', ')
}

function selectSql(spec: TableSpec, blocked: Set<string>): string {
  if (spec.kind === 'sequence') return `SELECT last_value::text AS last_value, is_called::text AS is_called FROM ${ident(spec.name)}`
  const select = spec.columns.map(col => {
    const unreadable = col.fallback && needsOf(spec, col).some(([t, c]) => blocked.has(`${t}.${c}`))
    return selectExpression(col, unreadable ? col.fallback!.sql : col.sql)
  })
  return `SELECT ${select.join(', ')} FROM ${ident(spec.name)} WHERE ${archivedWhere(spec)} ORDER BY ${orderBy(spec)}`
}

// The archive holds receipts and bank references: owner-only from the first byte.
const DIR_MODE = 0o700
const FILE_MODE = 0o600

/** Writes a file in chunks and hashes what it writes. */
class Sink {
  private readonly hash = createHash('sha256')
  private chunk: string[] = []
  private size = 0
  private constructor(private readonly handle: FileHandle) {}
  static async open(file: string): Promise<Sink> { return new Sink(await open(file, 'wx', FILE_MODE)) }
  async write(text: string): Promise<void> {
    this.chunk.push(text); this.size += text.length
    if (this.size >= 1 << 20) await this.flush()
  }
  private async flush(): Promise<void> {
    if (!this.chunk.length) return
    const buffer = Buffer.from(this.chunk.join(''), 'utf8')
    this.hash.update(buffer)
    await this.handle.write(buffer)
    this.chunk = []; this.size = 0
  }
  async finish(): Promise<string> { await this.flush(); await this.handle.sync(); await this.handle.close(); return this.hash.digest('hex') }
}

type Context = { snapshot: Snapshot; root: string; blocked: Set<string>; files: Record<string, string>; exclusions: ExclusionRecord[]; receipts: { count: number; bytes: number } }

async function assertKnownActions(snapshot: Snapshot): Promise<void> {
  const known = new Set(BILLING_ACTIONS)
  const actions = (await snapshot.rows('SELECT action FROM audit_events GROUP BY action ORDER BY action COLLATE "C"')).map(r => r.action!)
  const unknown = actions.filter(action => BILLING_ACTION_PREFIXES.some(prefix => action.startsWith(prefix)) && !known.has(action))
  if (unknown.length) throw new ArchiveAbort(`audit actions of a billing family that the registry does not know: ${unknown.join(', ')}`)
}

async function exclusionFigures(ctx: Context, spec: TableSpec): Promise<{ source: number; excluded: Record<string, number> }> {
  const source = Number((await ctx.snapshot.rows(`SELECT count(*)::text AS n FROM ${ident(spec.name)}`))[0]!.n)
  const excluded: Record<string, number> = {}
  if (!spec.exclusions?.length) return { source, excluded }
  const rows = await ctx.snapshot.rows(`SELECT r AS reason, count(*)::text AS n FROM (SELECT ${reasonCase(spec)} AS r FROM ${ident(spec.name)}) s WHERE r IS NOT NULL GROUP BY r ORDER BY r COLLATE "C"`)
  for (const row of rows) {
    excluded[row.reason!] = Number(row.n)
    const spec_ = spec.exclusions.find(e => e.reason === row.reason)!
    const ids = spec_.listIds
      ? (await ctx.snapshot.rows(`SELECT k FROM (SELECT ${reasonCase(spec)} AS r, ${keyExpression(spec)} AS k FROM ${ident(spec.name)}) s WHERE r = $1 ORDER BY k COLLATE "C"`, [row.reason])).map(r => r.k!)
      : undefined
    ctx.exclusions.push({ table: spec.name, reason: row.reason!, count: Number(row.n), ...(ids ? { ids } : {}) })
  }
  return { source, excluded }
}

async function writeTable(ctx: Context, spec: TableSpec): Promise<TableEntry> {
  const { source, excluded } = await exclusionFigures(ctx, spec)
  const file = tableFile(spec.name)
  const sink = await Sink.open(path.join(ctx.root, file))
  const deleted: string[] = []
  let archived = 0
  try {
    for await (const batch of ctx.snapshot.cursor(selectSql(spec, ctx.blocked))) {
      for (const row of batch) {
        const extra: Record<string, string> = {}
        if (spec.name === 'payment_receipts') extra.file = await writeReceipt(ctx, row, deleted)
        await sink.write(serializeRow(spec, row, extra))
        archived++
      }
    }
  } catch (error) { await sink.finish().catch(() => undefined); throw error }
  const sha256 = await sink.finish()
  ctx.files[file] = sha256
  const excludedTotal = Object.values(excluded).reduce((a, b) => a + b, 0)
  if (spec.kind !== 'sequence' && source !== archived + excludedTotal) throw new ArchiveAbort(`${spec.name}: ${source} source rows but ${archived} archived and ${excludedTotal} excluded`)
  if (deleted.length) ctx.exclusions.push({ table: spec.name, reason: 'content_deleted', count: deleted.length, ids: deleted.sort(compareText) })
  return { source_rows: source, archived_rows: archived, excluded_rows: excluded, file, sha256, columns_excluded: spec.withheld }
}

/** Reads one receipt's file inside the snapshot, checks it against its row and writes it. Returns the JSON text of the row's `file` value. */
async function writeReceipt(ctx: Context, row: Record<string, string | null>, deleted: string[]): Promise<string> {
  const id = row.id!
  const content = (await ctx.snapshot.query('SELECT content FROM payment_receipts WHERE id = $1', [id])).rows[0]?.content as Buffer | null | undefined
  if (content === undefined) throw new ArchiveAbort(`payment_receipts ${id}: the row vanished inside the snapshot`)
  if (content === null) {
    if (row.content_deleted_at === null) throw new ArchiveAbort(`payment_receipts ${id}: no content and no content_deleted_at`)
    deleted.push(id)
    return 'null'
  }
  if (row.content_deleted_at !== null) throw new ArchiveAbort(`payment_receipts ${id}: content present and content_deleted_at set`)
  if (content.length !== Number(row.size_bytes)) throw new ArchiveAbort(`payment_receipts ${id}: stored file is ${content.length} bytes, the row says ${row.size_bytes}`)
  if (sha256Hex(content) !== row.sha256) throw new ArchiveAbort(`payment_receipts ${id}: stored file does not match its sha256`)
  const extension = EXTENSIONS[row.media_type!]
  if (!extension) throw new ArchiveAbort(`payment_receipts ${id}: unknown media type`)
  const file = `receipts/${id}.${extension}`
  await writeFile(path.join(ctx.root, file), content, { flag: 'wx', mode: FILE_MODE })
  ctx.files[file] = row.sha256!
  ctx.receipts.count++; ctx.receipts.bytes += content.length
  return jsonString(file)
}

/** The control totals again, but as SQL over the snapshot: an independent route to the figures the files give. */
async function totalsFromSql(snapshot: Snapshot): Promise<ControlTotals> {
  const spec = (name: string) => TABLES.find(t => t.name === name)!
  const grouped = async (name: GroupName, table: string, keyExpressions: Record<string, string> = {}) => {
    const { keys, sums } = GROUP_SPECS[name]
    const select = [...keys.map(k => `${keyExpressions[k] ?? ident(k)}::text AS ${ident(k)}`), 'count(*)::text AS count', ...sums.map(s => `sum(${ident(s)})::text AS ${ident(s)}`)]
    const rows = await snapshot.rows(`SELECT ${select.join(', ')} FROM ${ident(table)} WHERE ${archivedWhere(spec(table))} GROUP BY ${keys.map((_, i) => i + 1).join(', ')}`)
    return groupsFromSql(name, rows)
  }
  const mismatches = await snapshot.rows(`SELECT i.id FROM invoices i WHERE ${archivedWhere(spec('invoices')).replace(/\b(status)\b/g, 'i.$1')} AND (
    i.subtotal_minor <> coalesce((SELECT sum(l.amount_minor) FROM invoice_lines l WHERE l.invoice_id = i.id AND l.kind <> 'tax'), 0)
    OR i.tax_minor <> coalesce((SELECT sum(l.amount_minor) FROM invoice_lines l WHERE l.invoice_id = i.id AND l.kind = 'tax'), 0)
    OR i.total_minor <> i.subtotal_minor + i.tax_minor) ORDER BY i.id`)
  return {
    invoices: await grouped('invoices', 'invoices'), invoice_line_mismatches: mismatches.map(r => r.id!).sort(compareText),
    adjustments: await grouped('adjustments', 'invoice_adjustments'), attempts: await grouped('attempts', 'payment_attempts'), events: await grouped('events', 'payment_events'),
    ai_topups: await grouped('ai_topups', 'ai_topups', { refunded: '(refunded_at IS NOT NULL)' }),
  }
}

async function redactions(snapshot: Snapshot): Promise<Redaction[]> {
  const out: Redaction[] = []
  const audit = TABLES.find(t => t.name === 'audit_events')!
  for (const row of await snapshot.rows(AUDIT_METADATA_DROPPED_SQL.replace('%WHERE%', archivedWhere(audit)))) out.push({ table: 'audit_events', column: 'metadata', key: row.key!, count: Number(row.count) })
  const outbox = TABLES.find(t => t.name === 'commercial_outbox')!
  const dropped = (await snapshot.rows(`SELECT count(*) FILTER (WHERE payload ? 'error')::text AS error, count(*) FILTER (WHERE payload ? 'token')::text AS token FROM commercial_outbox WHERE ${archivedWhere(outbox)}`))[0]!
  for (const key of ['error', 'token']) if (Number(dropped[key]) > 0) out.push({ table: 'commercial_outbox', column: 'payload', key, count: Number(dropped[key]) })
  return out
}

async function syncPath(target: string): Promise<void> {
  const handle = await open(target, 'r')
  try { await handle.sync() } finally { await handle.close() }
}

export async function exportArchive(options: ExportOptions): Promise<ExportResult> {
  const out = path.resolve(options.out)
  const partial = `${out}.partial`
  for (const target of [out, partial]) if (await stat(target).then(() => true, () => false)) throw new ArchiveAbort(`${target} already exists`)
  await mkdir(path.dirname(out), { recursive: true })
  await mkdir(partial, { mode: DIR_MODE })
  await mkdir(path.join(partial, 'tables'), { mode: DIR_MODE })
  await mkdir(path.join(partial, 'receipts'), { mode: DIR_MODE })
  try {
    const manifest = await runExport(options, partial)
    for (const file of await listFiles(partial)) await syncPath(path.join(partial, file))
    for (const dir of [path.join(partial, 'tables'), path.join(partial, 'receipts'), partial]) await syncPath(dir)
    await rename(partial, out)
    await chmod(out, DIR_MODE)
    await syncPath(path.dirname(out))
    return { dir: out, manifest }
  } catch (error) {
    await rm(partial, { recursive: true, force: true })
    throw error
  }
}

async function runExport(options: ExportOptions, root: string): Promise<Manifest> {
  const snapshot = await Snapshot.open(options.url, options.hook)
  try {
    const facts = await sourceFacts(snapshot)
    const coverage = await proveCoverage(snapshot)
    const { blocked, anomalies: readable } = await proveReadable(snapshot)
    await assertKnownActions(snapshot)
    const ctx: Context = { snapshot, root, blocked, files: {}, exclusions: [], receipts: { count: 0, bytes: 0 } }
    const tables: Record<string, TableEntry> = {}
    for (const spec of TABLES) tables[spec.name] = await writeTable(ctx, spec)
    const sqlTotals = await totalsFromSql(snapshot)
    const dropped = await redactions(snapshot)
    return await finish({ ctx, options, facts, coverage, readable, tables, sqlTotals, dropped })
  } finally { await snapshot.close() }
}

type Finish = {
  ctx: Context; options: ExportOptions; facts: Awaited<ReturnType<typeof sourceFacts>>; coverage: Awaited<ReturnType<typeof proveCoverage>>; readable: string[]
  tables: Record<string, TableEntry>; sqlTotals: ControlTotals; dropped: Redaction[]
}

async function finish({ ctx, options, facts, coverage, readable, tables, sqlTotals, dropped }: Finish): Promise<Manifest> {
  const { root, files } = ctx
  // The figures from the files must equal the figures from the snapshot, or a row was lost or changed on its way into a file.
  const totals = await totalsFromFiles(root)
  for (const key of Object.keys(totals) as (keyof ControlTotals)[])
    if (JSON.stringify(totals[key]) !== JSON.stringify(sqlTotals[key])) throw new ArchiveAbort(`control totals differ between the snapshot and the data files: ${key}`)
  ctx.exclusions.sort((a, b) => compareText(`${a.table}.${a.reason}`, `${b.table}.${b.reason}`))
  const anomalies: Anomaly[] = [...await closureAnomalies(root, ctx.exclusions)]
  for (const kind of readable) anomalies.push({ kind, table: 'payment_methods', column: 'token_present', count: tables.payment_methods!.archived_rows })
  if (totals.invoice_line_mismatches.length) anomalies.push({ kind: 'invoice_lines_do_not_add_up', table: 'invoices', column: 'subtotal_minor', count: totals.invoice_line_mismatches.length, sample_ids: totals.invoice_line_mismatches.slice(0, 20) })
  anomalies.sort((a, b) => compareText(`${a.kind}.${a.table}.${a.column}`, `${b.kind}.${b.table}.${b.column}`))

  const documents: Record<string, string> = {
    'schema.json': `${JSON.stringify(schemaDocument(coverage.externalReferences), null, 2)}\n`,
    'README.txt': README_TEXT,
  }
  const blocks = await buildBlocks(root)
  documents['index.txt'] = indexText(blocks)
  documents['index.html'] = indexHtml(blocks)
  for (const [file, text] of Object.entries(documents)) { await writeFile(path.join(root, file), text, { flag: 'wx', mode: FILE_MODE }); files[file] = sha256Hex(text) }

  await writeFile(path.join(root, SUMS_FILE), sumsText(files), { flag: 'wx', mode: FILE_MODE })
  const rows = Object.values(tables).reduce((sum, t) => sum + t.archived_rows, 0)
  const manifest: Manifest = {
    format: ARCHIVE_FORMAT, tool_version: TOOL_VERSION,
    source: { ...facts, schema_version: SCHEMA_VERSION, label: options.label ?? null },
    tables, totals: { tables: TABLES.length, rows, receipts: ctx.receipts.count, receipts_bytes: ctx.receipts.bytes },
    control_totals: totals, invoice_numbers: await invoiceNumbersFromFiles(root), redactions: dropped.sort((a, b) => compareText(`${a.table}.${a.key}`, `${b.table}.${b.key}`)), anomalies,
    exclusions: ctx.exclusions, files: Object.fromEntries(Object.keys(files).sort(compareText).map(f => [f, files[f]!])), data_checksum: dataChecksum(files),
  }
  await writeFile(path.join(root, MANIFEST_FILE), `${JSON.stringify(manifest, null, 2)}\n`, { flag: 'wx', mode: FILE_MODE })
  return manifest
}
