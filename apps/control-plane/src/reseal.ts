import type { Pool } from 'pg'
import { boxKeyId, open, seal } from './admin-auth/crypto.js'
import { transaction } from './db.js'
import type { Keyring } from './shared/keyring.js'
import { SEALED_COLUMNS, type SealedColumn } from './sealed-columns.js'

/** What `reseal` found, with no secret in it: values by the key id they name (`unreadable` for a box with no readable id), how many opened, how many did not. */
export type Census = { by_key_id: Record<string, number>; opened: number; failed: number }
export type ResealResult = { census: Census; ok: boolean }

const quote = (identifier: string): string => `"${identifier}"`

function named(box: Buffer): string {
  try { return boxKeyId(box) } catch { return 'unreadable' }
}

/** Counts one value and, outside a check, writes it under the current key when it names another. A value that does not open is counted and left as it is. */
async function resealValue(db: Pool, ring: Keyring, column: SealedColumn, key: string, check: boolean, census: Census): Promise<void> {
  await transaction(db, async (client) => {
    const { table, keyColumn, column: name } = column
    const row = (await client.query(`SELECT ${quote(name)} AS box FROM ${quote(table)} WHERE ${quote(keyColumn)}=$1 FOR UPDATE`, [key])).rows[0]
    if (!row?.box) return
    const box = row.box as Buffer
    const id = named(box)
    census.by_key_id[id] = (census.by_key_id[id] ?? 0) + 1
    let plain: Buffer
    try { plain = open(ring, box, column.aad(key)) } catch { census.failed += 1; return }
    census.opened += 1
    if (id !== ring.currentId && !check) await client.query(`UPDATE ${quote(table)} SET ${quote(name)}=$2 WHERE ${quote(keyColumn)}=$1`, [key, seal(ring, plain, column.aad(key))])
  })
}

/**
 * Opens every sealed value under the key id it names and, unless `check`, writes it under the current id, one row at a time (a rerun changes nothing).
 * It is `ok` only when every value opens and, in a check, already names the current id: the proof that a retired key can leave the ring.
 */
export async function resealAll(db: Pool, ring: Keyring, check: boolean): Promise<ResealResult> {
  const census: Census = { by_key_id: {}, opened: 0, failed: 0 }
  for (const column of SEALED_COLUMNS) {
    const keys = (await db.query(`SELECT ${quote(column.keyColumn)}::text AS key FROM ${quote(column.table)} WHERE ${quote(column.column)} IS NOT NULL ORDER BY 1`)).rows
    for (const { key } of keys) await resealValue(db, ring, column, key as string, check, census)
  }
  const onlyCurrent = Object.keys(census.by_key_id).every(id => id === ring.currentId)
  return { census, ok: census.failed === 0 && (!check || onlyCurrent) }
}
