// What an archive says about itself (manifest.json, SHA256SUMS, schema.json) and the figures derived from its own data
// files: control totals, reference closure and invoice number ranges. The export computes the figures in SQL and from the
// files it wrote and requires them to agree; verify computes them from the files alone and compares with the manifest.
import { createHash } from 'node:crypto'
import { createReadStream } from 'node:fs'
import { readdir, readFile } from 'node:fs/promises'
import { createInterface } from 'node:readline'
import path from 'node:path'
import { compareText, keyOf, sha256Hex } from './canonical.js'
import { ARCHIVE_FORMAT, SCHEMA_VERSION, TABLES, TOOL_VERSION, type TableSpec, type Withheld } from './registry.js'

export type TableEntry = { source_rows: number; archived_rows: number; excluded_rows: Record<string, number>; file: string; sha256: string; columns_excluded: Withheld[] }
export type Anomaly = { kind: string; table: string; column: string; count: number; sample_ids?: string[] }
export const LINE_MISMATCH_KIND = 'invoice_lines_do_not_add_up'
/** The anomaly records for invoices whose lines do not add up: none when `ids` is empty, otherwise one record with the first SAMPLE ids. */
export const lineMismatchAnomalies = (ids: string[]): Anomaly[] =>
  (ids.length ? [{ kind: LINE_MISMATCH_KIND, table: 'invoices', column: 'subtotal_minor', count: ids.length, sample_ids: ids.slice(0, 20) }] : [])
export const sortAnomalies = (anomalies: Anomaly[]): Anomaly[] => anomalies.sort((a, b) => compareText(`${a.kind}.${a.table}.${a.column}`, `${b.kind}.${b.table}.${b.column}`))

export type ExclusionRecord = { table: string; reason: string; count: number; ids?: string[] }
export type Redaction = { table: string; column: string; key: string; count: number }
type Group = Record<string, string | number>
export type ControlTotals = {
  invoices: Group[]
  /** Invoices whose lines do not add up to their subtotal, tax or total (sorted ids). */
  invoice_line_mismatches: string[]
  adjustments: Group[]
  attempts: Group[]
  events: Group[]
  ai_topups: Group[]
  pack_credits: Group[]
}
/**
 * The numbers are one global sequence (NSQ-YYYY-NNNNNN, the suffix never restarts): `range.to` is the larger of the highest suffix and the last
 * value the sequence issued, and `missing` lists, as ranges, every suffix from 1 to `range.to` that no archived invoice carries.
 */
export type InvoiceNumbers = {
  years: Record<string, { count: number; min: string; max: string }>
  range: { to: string; sequence_last_issued: string | null }
  missing: { count: number; ranges: string[]; truncated: boolean }
  unparsed: string[]
}
export type Manifest = {
  format: string
  tool_version: string
  source: { current_database: string; server_version: string; server_address: string | null; server_port: string | null; schema_version: number; snapshot: string; transaction_time: string; restored_at: string | null; label: string | null }
  tables: Record<string, TableEntry>
  totals: { tables: number; rows: number; receipts: number; receipts_bytes: number }
  control_totals: ControlTotals
  invoice_numbers: InvoiceNumbers
  redactions: Redaction[]
  /** Real problems only: an unresolved or excluded reference, lines that do not add up. */
  anomalies: Anomaly[]
  /** NULL values of nullable references, counted per `table.column`. A NULL parent is normal data, not an anomaly. */
  null_references: Record<string, number>
  exclusions: ExclusionRecord[]
  files: Record<string, string>
  data_checksum: string
}

export const tableFile = (name: string) => `tables/${name}.ndjson`
export const MANIFEST_FILE = 'manifest.json'
export const SUMS_FILE = 'SHA256SUMS'

/** The text of SHA256SUMS: `sha256sum -c` reads it as is. Sorted by path, so the same files give the same text. */
export const sumsText = (files: Record<string, string>): string =>
  Object.keys(files).sort(compareText).map(file => `${files[file]}  ${file}\n`).join('')
export const dataChecksum = (files: Record<string, string>): string => sha256Hex(sumsText(files))

export async function hashFile(file: string): Promise<{ sha256: string; bytes: number }> {
  const hash = createHash('sha256')
  let bytes = 0
  for await (const chunk of createReadStream(file)) { hash.update(chunk as Buffer); bytes += (chunk as Buffer).length }
  return { sha256: hash.digest('hex'), bytes }
}

/** Every file below `dir`, as archive-relative paths with `/`. */
export async function listFiles(dir: string, base = ''): Promise<string[]> {
  const out: string[] = []
  for (const entry of await readdir(path.join(dir, base), { withFileTypes: true })) {
    const rel = base ? `${base}/${entry.name}` : entry.name
    if (entry.isDirectory()) out.push(...await listFiles(dir, rel)); else out.push(rel)
  }
  return out.sort(compareText)
}

export async function* readRows(dir: string, table: string): AsyncGenerator<Record<string, any>> {
  const lines = createInterface({ input: createReadStream(path.join(dir, tableFile(table)), 'utf8'), crlfDelay: Infinity })
  for await (const line of lines) if (line) yield JSON.parse(line)
}
export async function readJson<T>(file: string): Promise<T> { return JSON.parse(await readFile(file, 'utf8')) as T }

// ---------------------------------------------------------------------------------------------------------------------
// Control totals

export const GROUPS = {
  invoices: { keys: ['currency', 'exponent', 'status'], sums: ['subtotal_minor', 'tax_minor', 'total_minor'] },
  adjustments: { keys: ['kind', 'cause', 'status', 'currency'], sums: ['amount_minor'] },
  attempts: { keys: ['provider', 'mode', 'kind', 'status', 'currency'], sums: ['amount_minor'] },
  events: { keys: ['status', 'outcome', 'currency'], sums: ['amount_minor'] },
  ai_topups: { keys: ['refunded', 'currency'], sums: ['amount_minor', 'units'] },
  pack_credits: { keys: ['kind', 'state'], sums: ['amount'] },
} as const
export type GroupName = keyof typeof GROUPS
const sortGroups = (rows: Group[], keys: readonly string[]) => rows.sort((a, b) => compareText(keys.map(k => String(a[k])).join('\u0000'), keys.map(k => String(b[k])).join('\u0000')))

/** Groups already-aggregated rows (from SQL) into the shared shape: key values as text, count as a number, sums as text. */
export function groupsFromSql(name: GroupName, rows: Record<string, string | null>[]): Group[] {
  const { keys, sums } = GROUPS[name]
  return sortGroups(rows.map(row => ({ ...Object.fromEntries(keys.map(k => [k, String(row[k])])), count: Number(row.count), ...Object.fromEntries(sums.map(s => [s, String(row[s])])) })), keys)
}

class Grouper {
  private readonly map = new Map<string, { keys: Record<string, string>; count: number; sums: Record<string, bigint> }>()
  constructor(private readonly name: GroupName) {}
  add(row: Record<string, any>, derived: Record<string, string> = {}) {
    const { keys, sums } = GROUPS[this.name]
    const values = Object.fromEntries(keys.map(k => [k, String(derived[k] ?? row[k])]))
    const id = keys.map(k => values[k]).join('\u0000')
    const entry = this.map.get(id) ?? { keys: values, count: 0, sums: Object.fromEntries(sums.map(s => [s, 0n])) }
    entry.count++
    for (const s of sums) entry.sums[s]! += BigInt(row[s] ?? '0')
    this.map.set(id, entry)
  }
  result(): Group[] {
    const { keys, sums } = GROUPS[this.name]
    return sortGroups([...this.map.values()].map(e => ({ ...e.keys, count: e.count, ...Object.fromEntries(sums.map(s => [s, String(e.sums[s])])) })), keys)
  }
}

/** The control totals as they follow from the archive's own data files, on BigInt sums. */
export async function totalsFromFiles(dir: string): Promise<ControlTotals> {
  const invoices = new Grouper('invoices')
  const own = new Map<string, { subtotal: bigint; tax: bigint; total: bigint; lines: bigint; taxLines: bigint }>()
  for await (const row of readRows(dir, 'invoices')) {
    invoices.add(row)
    own.set(row.id, { subtotal: BigInt(row.subtotal_minor), tax: BigInt(row.tax_minor), total: BigInt(row.total_minor), lines: 0n, taxLines: 0n })
  }
  for await (const line of readRows(dir, 'invoice_lines')) {
    const invoice = own.get(line.invoice_id)
    if (!invoice) continue
    if (line.kind === 'tax') invoice.taxLines += BigInt(line.amount_minor); else invoice.lines += BigInt(line.amount_minor)
  }
  const mismatches = [...own].filter(([, v]) => v.lines !== v.subtotal || v.taxLines !== v.tax || v.total !== v.subtotal + v.tax).map(([id]) => id).sort(compareText)
  const group = async (name: GroupName, table: string, derive?: (row: Record<string, any>) => Record<string, string>) => {
    const grouper = new Grouper(name)
    for await (const row of readRows(dir, table)) grouper.add(row, derive?.(row))
    return grouper.result()
  }
  return {
    invoices: invoices.result(), invoice_line_mismatches: mismatches,
    adjustments: await group('adjustments', 'invoice_adjustments'), attempts: await group('attempts', 'payment_attempts'), events: await group('events', 'payment_events'),
    ai_topups: await group('ai_topups', 'ai_topups', row => ({ refunded: String(row.refunded_at !== null) })),
    pack_credits: await group('pack_credits', 'billing_source_pack_credits'),
  }
}

// ---------------------------------------------------------------------------------------------------------------------
// Reference closure

const SAMPLE = 20

/**
 * Follows every registry reference. A non-NULL value that is in no archived table and no excluded row is an `unresolved_reference`, one that
 * points at an excluded row an `excluded_reference`; a NULL value is only counted, per `table.column`.
 */
export async function referenceClosure(dir: string, exclusions: ExclusionRecord[]): Promise<{ anomalies: Anomaly[]; nullReferences: Record<string, number> }> {
  const targets = new Map<string, Set<string>>()
  for (const spec of TABLES) for (const ref of spec.refs ?? []) for (const to of ref.to) targets.set(to, new Set())
  for (const [target, set] of targets) {
    const [table, column] = target.split('.') as [string, string]
    for await (const row of readRows(dir, table)) set.add(String(row[column]))
  }
  const excluded = new Map<string, Set<string>>()
  for (const e of exclusions) { const set = excluded.get(e.table) ?? new Set(); for (const id of e.ids ?? []) set.add(id); excluded.set(e.table, set) }
  const found = new Map<string, Anomaly>()
  const nulls = new Map<string, number>()
  const note = (kind: string, spec: TableSpec, column: string, pk: string) => {
    const id = `${kind}\u0000${spec.name}\u0000${column}`
    const entry = found.get(id) ?? { kind, table: spec.name, column, count: 0, sample_ids: [] as string[] }
    entry.count++
    if (entry.sample_ids!.length < SAMPLE) entry.sample_ids!.push(pk)
    found.set(id, entry)
  }
  for (const spec of TABLES) {
    if (!spec.refs?.length) continue
    for await (const row of readRows(dir, spec.name)) {
      const pk = keyOf(spec, row)
      for (const ref of spec.refs) {
        if (ref.when && row[ref.when.column] !== ref.when.value) continue
        const value = row[ref.column]
        if (value === null || value === undefined) { const name = `${spec.name}.${ref.column}`; nulls.set(name, (nulls.get(name) ?? 0) + 1); continue }
        if (ref.to.some(to => targets.get(to)!.has(String(value)))) continue
        if (ref.to.some(to => excluded.get(to.split('.')[0]!)?.has(String(value)))) note('excluded_reference', spec, ref.column, pk)
        else note('unresolved_reference', spec, ref.column, pk)
      }
    }
  }
  return {
    anomalies: sortAnomalies([...found.values()]),
    nullReferences: Object.fromEntries([...nulls].sort(([a], [b]) => compareText(a, b))),
  }
}

// ---------------------------------------------------------------------------------------------------------------------
// Invoice numbers

const MAX_MISSING_RANGES = 200

/** The ranges of the integers in 1..`to` that `numbers` (sorted, unique) does not hold, as text, with how many integers they cover. */
function missingRanges(numbers: bigint[], to: bigint): InvoiceNumbers['missing'] {
  const ranges: string[] = []
  let count = 0n, previous = 0n, total = 0
  const gap = (from: bigint, until: bigint) => {
    if (until < from) return
    count += until - from + 1n; total++
    if (ranges.length < MAX_MISSING_RANGES) ranges.push(from === until ? String(from) : `${from}-${until}`)
  }
  for (const number of numbers) { gap(previous + 1n, number - 1n); previous = number }
  gap(previous + 1n, to)
  return { count: Number(count), ranges, truncated: total > ranges.length }
}

/**
 * The numbers of the archived invoices: per year how many and the lowest and highest suffix, then the suffixes missing from the one global
 * sequence between 1 and the larger of the highest suffix and the sequence's last issued value (read from the archived sequence row).
 */
export async function invoiceNumbersFromFiles(dir: string): Promise<InvoiceNumbers> {
  const byYear = new Map<string, bigint[]>()
  const unparsed: string[] = []
  for await (const row of readRows(dir, 'invoices')) {
    if (row.number === null) continue
    const match = /^[A-Z]+-(\d{4})-(\d+)$/.exec(row.number)
    if (!match) { unparsed.push(row.number); continue }
    byYear.set(match[1]!, [...(byYear.get(match[1]!) ?? []), BigInt(match[2]!)])
  }
  const bySuffix = (a: bigint, b: bigint) => (a < b ? -1 : a > b ? 1 : 0)
  const years: InvoiceNumbers['years'] = {}
  for (const year of [...byYear.keys()].sort(compareText)) {
    const numbers = byYear.get(year)!.sort(bySuffix)
    years[year] = { count: numbers.length, min: String(numbers[0]), max: String(numbers[numbers.length - 1]) }
  }
  const all = [...new Set([...byYear.values()].flat().map(String))].map(BigInt).sort(bySuffix)
  let lastIssued: bigint | null = null
  for await (const row of readRows(dir, 'invoice_number_seq')) lastIssued = row.is_called ? BigInt(row.last_value) : BigInt(row.last_value) - 1n
  const to = lastIssued !== null && lastIssued > (all[all.length - 1] ?? 0n) ? lastIssued : (all[all.length - 1] ?? 0n)
  return { years, range: { to: String(to), sequence_last_issued: lastIssued === null ? null : String(lastIssued) }, missing: missingRanges(all, to), unparsed: unparsed.sort(compareText) }
}

// ---------------------------------------------------------------------------------------------------------------------
// schema.json

/** What each file means: columns and types, the key, the order, what is withheld and why, the row exclusions. Static for a given registry and source. */
export function schemaDocument(externalReferences: { table: string; column: string; to: string }[]) {
  return {
    format: ARCHIVE_FORMAT, tool_version: TOOL_VERSION, schema_version: SCHEMA_VERSION,
    notes: ['Every data line is one JSON object with the columns below in this order.',
      'Timestamps are UTC, microseconds, ending in Z. Dates are YYYY-MM-DD. bigint and numeric are strings. int, boolean and JSON columns are native JSON.',
      'Money is in minor units; the exponent next to it says how many decimals the major unit has.'],
    tables: Object.fromEntries(TABLES.map(spec => [spec.name, {
      tier: spec.tier, file: tableFile(spec.name), kind: spec.kind ?? 'table', key: spec.key, order: spec.key.length ? spec.key : ['(one row)'],
      columns: [...spec.columns.map(col => ({ name: col.name, type: col.type, derived: col.needs !== undefined ? true : undefined,
        json_keys: col.json ? col.json.tree : undefined })), ...(spec.extra ?? []).map(name => ({ name, type: 'text', note: 'archive path of the receipt file, or null when the file was deleted' }))],
      withheld: spec.withheld, exclusions: (spec.exclusions ?? []).map(e => ({ reason: e.reason, where: e.where })), note: spec.note,
    }])),
    external_references: externalReferences.sort((a, b) => compareText(`${a.table}.${a.column}`, `${b.table}.${b.column}`)),
  }
}
