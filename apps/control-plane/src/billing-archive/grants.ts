// The SQL that gives a read-only role exactly what the export reads: column-level SELECT on each archived table's real
// database columns (never a withheld one), the receipt content, the restore marker and the invoice number sequence.
// It is derived from the registry (the same column and `needs` lists snapshot.ts checks with has_column_privilege), so it cannot drift from the export.
import { ArchiveAbort } from './canonical.js'
import { TABLES, type TableSpec } from './registry.js'

const ROLE_NAME = /^[a-z_][a-z0-9_]*$/

/** The real database columns of a table the export selects: its plain columns and what its derived columns read, minus the withheld ones. */
function readableColumns(spec: TableSpec): string[] {
  const columns = new Set<string>()
  for (const col of spec.columns) {
    // A derived column with `needs` is not in the database; one with SQL and no `needs` (an outbox or audit payload) is a real column read through SQL.
    if (!col.sql || !col.needs) columns.add(col.name)
    for (const [table, column] of col.needs ?? []) if (table === spec.name) columns.add(column)
  }
  for (const w of spec.withheld) columns.delete(w.column)
  if (spec.name === 'payment_receipts') columns.add('content')
  return [...columns]
}

function assertNestedWithheldIsStripped(spec: TableSpec): void {
  const granted = readableColumns(spec)
  for (const { column } of spec.withheld) {
    const [name, ...path] = column.split('.')
    if (!path.length || !granted.includes(name!)) continue
    if (!spec.columns.find(col => col.name === name)?.sql) throw new ArchiveAbort(`${spec.name}.${column} is withheld inside a column the role can read whole, and the registry does not strip it in SQL`)
  }
}

/** `GRANT` statements for `role`, one per line group; CREATE ROLE and CONNECT stay in the runbook. */
export function grantStatements(role: string): string[] {
  if (!ROLE_NAME.test(role)) throw new ArchiveAbort('the role name must match [a-z_][a-z0-9_]*')
  const statements = [`GRANT USAGE ON SCHEMA public TO ${role};`]
  for (const spec of TABLES) {
    if (spec.kind === 'sequence') { statements.push(`GRANT SELECT ON "${spec.name}" TO ${role};`); continue }
    assertNestedWithheldIsStripped(spec)
    statements.push(`GRANT SELECT (${readableColumns(spec).map(column => `"${column}"`).join(', ')}) ON "${spec.name}" TO ${role};`)
  }
  statements.push(`GRANT SELECT ("restored_at") ON "control_plane_state" TO ${role};`)
  return statements
}
