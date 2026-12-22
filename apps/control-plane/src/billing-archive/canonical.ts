// Canonical serialization of the archive's data lines, and the two guards every emitted value goes through: the key
// allow-list of a JSON column and the scan for secrets. Nothing here reads the database.
import { createHash } from 'node:crypto'
import { DENIED_KEYS, type Col, type TableSpec, type Tree } from './registry.js'

/** A refusal the run stops on. The message names a table, column, key path or primary key, never a value. */
export class ArchiveAbort extends Error {}

export const sha256Hex = (data: string | Uint8Array): string => createHash('sha256').update(data).digest('hex')

/** Code-unit order, the same on every machine; the archive never relies on a locale. */
export const compareText = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0)

/** A JSON string: standard escaping, plus U+2028 and U+2029 so a line never splits in a reader that treats them as line ends. */
export function jsonString(value: string): string {
  return JSON.stringify(value).replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029')
}

const SECRET_PATTERNS: [label: string, pattern: RegExp][] = [
  ['live or test provider key', /(?:sk|pk)_(?:live|test)_/i],
  ['webhook signing secret', /whsec_/i],
  ['bearer credential', /Bearer /i],
  ['JWT', /eyJ[A-Za-z0-9_-]{10,}/],
  ['PEM block', /-----BEGIN [A-Z ]+-----/i],
]
const KEY_ID = /^[a-z0-9_-]{1,32}$/
// A sealed box is `len(1) key_id iv(12) tag(16) body` (admin-auth/crypto.ts); in a JSON payload it travels base64 encoded.
function looksLikeSealedBox(value: string): boolean {
  if (value.length < 48 || !/^[A-Za-z0-9+/]+={0,2}$/.test(value) || /^[0-9a-f]+$/.test(value)) return false
  const bytes = Buffer.from(value, 'base64')
  const length = bytes[0] ?? 0
  return length > 0 && bytes.length >= 1 + length + 12 + 16 && KEY_ID.test(bytes.subarray(1, 1 + length).toString('latin1'))
}
/** The label of the first secret shape in `value`, or null. */
export function secretShape(value: string): string | null {
  for (const [label, pattern] of SECRET_PATTERNS) if (pattern.test(value)) return label
  return looksLikeSealedBox(value) ? 'sealed box' : null
}

export type Where = { table: string; column: string; pk: string }
const at = (where: Where) => `${where.table}.${where.column} (pk ${where.pk})`

export function scanValue(value: string, where: Where): void {
  const label = secretShape(value)
  if (label) throw new ArchiveAbort(`value scan: a ${label} shape in ${at(where)}`)
}

/**
 * Checks one JSON column against its key tree and scans every string in it. An unknown key aborts naming the key path; a
 * denied key aborts unless the tree names it; arrays are transparent; `'*'` stands for any key of a map.
 */
export function checkJson(text: string, tree: Tree, where: Where): void {
  const walk = (value: unknown, node: Tree, path: string[]): void => {
    if (Array.isArray(value)) { for (const item of value) walk(item, node, path); return }
    if (value === null) return
    if (typeof value === 'string') { scanValue(value, where); return }
    if (typeof value !== 'object') return
    for (const [key, child] of Object.entries(value)) {
      // Own keys only: `node[key]` would read the prototype for a key such as constructor or toString and let it past every check.
      const named = node !== true && Object.hasOwn(node, key) ? node[key] : undefined
      const wildcard = node === true ? true : Object.hasOwn(node, '*') ? node['*'] : undefined
      const next = named ?? wildcard
      if (next === undefined) throw new ArchiveAbort(`unknown key ${[...path, key].join('.')} in ${at(where)}`)
      if (named === undefined && DENIED_KEYS.has(key)) throw new ArchiveAbort(`denied key ${[...path, node === true ? key : '*'].join('.')} in ${at(where)}`)
      walk(child, next, [...path, node !== true && named === undefined ? '*' : key])
    }
  }
  walk(JSON.parse(text), tree, [])
}

/** The primary key of a row as one string, for abort messages and keyed comparisons. */
export const keyOf = (spec: TableSpec, row: Record<string, string | null>): string => (spec.key.length ? spec.key.map(column => row[column] ?? '').join('/') : spec.name)

/** Tables whose keys are customers' chosen names: a message counts their rows and never names a key. */
const KEY_NOT_PRINTED = new Set(['workspace_slugs'])
export const keysArePrinted = (table: string): boolean => !KEY_NOT_PRINTED.has(table)
/** The key as a message may show it: the primary key, or a fixed phrase for a table whose keys are not printed. */
export const printableKey = (spec: TableSpec, row: Record<string, string | null>): string => (keysArePrinted(spec.name) ? keyOf(spec, row) : 'key not printed')

/** The SQL that yields one column's text. A timestamp is cut to microseconds in UTC with a `Z`; everything else is cast to text. */
export function selectExpression(col: Col, sql = col.sql): string {
  const name = `"${col.name}"`
  if (sql) return `(${sql})::text AS ${name}`
  switch (col.type) {
    case 'ts': return `to_char(${name} AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS ${name}`
    case 'intarray': return `to_jsonb(${name})::text AS ${name}`
    default: return `${name}::text AS ${name}`
  }
}

const INTEGER = /^-?\d+$/
/** One column's value as the text it takes in a line. Strings are JSON strings; integers, booleans and JSON are raw. */
function valueText(col: Col, value: string | null, where: Where, tree?: Tree): string {
  if (value === null) return 'null'
  if (typeof value !== 'string') throw new ArchiveAbort(`${at(where)} is not text: binary values never reach a data file`)
  switch (col.type) {
    case 'int': if (!INTEGER.test(value)) throw new ArchiveAbort(`${at(where)} is not an integer`); return value
    case 'bool': if (value !== 'true' && value !== 'false') throw new ArchiveAbort(`${at(where)} is not a boolean`); return value
    case 'json': case 'intarray': {
      if (col.type === 'json' && tree !== undefined) checkJson(value, tree, where)
      else JSON.parse(value)
      return value.replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029')
    }
    case 'bigint': if (!INTEGER.test(value)) throw new ArchiveAbort(`${at(where)} is not an integer`)
    // falls through: a bigint is emitted as a string so it survives readers whose numbers are doubles
    default: scanValue(value, where); return jsonString(value)
  }
}

/** One canonical data line: the registry's column order, `\n` at the end. `extra` are the file-only columns (already JSON text). */
export function serializeRow(spec: TableSpec, row: Record<string, string | null>, extra: Record<string, string> = {}): string {
  const pk = printableKey(spec, row)
  const parts = spec.columns.map(col => `${jsonString(col.name)}:${valueText(col, row[col.name] ?? null, { table: spec.name, column: col.name, pk }, col.json?.tree)}`)
  for (const name of spec.extra ?? []) parts.push(`${jsonString(name)}:${extra[name] ?? 'null'}`)
  return `{${parts.join(',')}}\n`
}
