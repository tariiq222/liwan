import type { Pool, PoolClient } from 'pg'
import { boxKeyId, open, seal } from './admin-auth/crypto.js'
import { lockPaymentTokenWrites, paymentTokenFingerprint } from './commercial/payment-token.js'
import { lockSchemaMigrations, transaction } from './db.js'
import type { Keyring } from './shared/keyring.js'
import { SEALED_COLUMNS, type SealedColumn } from './sealed-columns.js'

/** Verified and failed boxes by ring. The census contains no secret or plaintext. */
export type Census = { by_key_id: Record<string, number>; opened: number; failed: number }
type Rings = { admin?: Keyring; paymentTokens: Keyring }
export type ResealResult = { census: Record<SealedColumn['ring'], Census>; ok: boolean }
const emptyCensus = (): Census => ({ by_key_id: Object.create(null), opened: 0, failed: 0 })
const quote = (identifier: string): string => `"${identifier}"`

function named(box: Buffer): string {
  try { return boxKeyId(box) } catch { return 'unreadable' }
}

/** With a row lock for resealing, or under table locks for a consistent read-only check. */
async function resealValue(client: PoolClient, ring: Keyring | undefined, column: SealedColumn, key: string, check: boolean, census: Census): Promise<boolean> {
  const { table, keyColumn, column: name } = column
  const paymentToken = column.ring === 'paymentTokens'
  const row = (await client.query(`SELECT ${quote(name)} AS box${paymentToken ? ',token_fingerprint' : ''} FROM ${quote(table)} WHERE ${quote(keyColumn)}=$1${check ? '' : ' FOR UPDATE'}`, [key])).rows[0]
  if (!row?.box) return true
  const box = row.box as Buffer
  const id = named(box)
  census.by_key_id[id] = (census.by_key_id[id] ?? 0) + 1
  if (!ring) { census.failed += 1; return false }
  const aad = column.aad(key)
  let plain: Buffer
  try { plain = open(ring, box, aad) } catch { census.failed += 1; return false }
  if (paymentToken && (!Buffer.isBuffer(row.token_fingerprint) || !paymentTokenFingerprint(ring.secrets.get(id)!, plain).equals(row.token_fingerprint))) {
    census.failed += 1
    return false
  }
  if (id !== ring.currentId && !check) {
    const next = seal(ring, plain, aad)
    const values = [key, next]
    if (paymentToken) values.push(paymentTokenFingerprint(ring.secrets.get(ring.currentId)!, plain))
    await client.query(`UPDATE ${quote(table)} SET ${quote(name)}=$2${paymentToken ? ',token_fingerprint=$3' : ''} WHERE ${quote(keyColumn)}=$1`, values)
  }
  census.opened += 1
  return id === ring.currentId
}

const sealedKeys = async (db: Pick<Pool | PoolClient, 'query'>, column: SealedColumn) => (await db.query<{ key: string }>(
  `SELECT ${quote(column.keyColumn)}::text AS key FROM ${quote(column.table)} WHERE ${quote(column.column)} IS NOT NULL ORDER BY 1`)).rows

/** Verify that every box and fingerprint is current, or reseal old ones one row at a time. */
export async function resealAll(db: Pool, rings: Rings, check: boolean): Promise<ResealResult> {
  const census = { admin: emptyCensus(), paymentTokens: emptyCensus() }
  if (check) return transaction(db, async client => {
    await lockSchemaMigrations(client)
    // Keep DDL behind this transaction before fencing payment-token writes. ACCESS SHARE does not block the
    // ROW EXCLUSIVE lock ordinary writers take before their statement trigger reaches the advisory fence.
    const adminTables = SEALED_COLUMNS.filter(column => column.ring === 'admin').map(column => quote(column.table))
    await client.query(`LOCK TABLE ${adminTables.join(',')} IN SHARE MODE`)
    await client.query('LOCK TABLE payment_methods IN ACCESS SHARE MODE')
    await lockPaymentTokenWrites(client, 'exclusive')
    let ok = true
    for (const column of SEALED_COLUMNS) {
      for (const { key } of await sealedKeys(client, column)) {
        if (!(await resealValue(client, rings[column.ring], column, key, true, census[column.ring]))) ok = false
      }
    }
    return { census, ok }
  })
  for (const column of SEALED_COLUMNS) {
    for (const { key } of await sealedKeys(db, column)) {
      try {
        await transaction(db, async client => {
          if (column.ring === 'paymentTokens') await lockPaymentTokenWrites(client)
          await resealValue(client, rings[column.ring], column, key, false, census[column.ring])
        })
      } catch (error) {
        const conflict = error as { code?: string; constraint?: string }
        if (column.ring !== 'paymentTokens' || conflict.code !== '23505' || conflict.constraint !== 'payment_methods_token_unique') throw error
        // The row update rolled back. Keep scanning so the census reports the conflict instead of claiming completion.
        census.paymentTokens.failed += 1
        console.error('[control-plane] reseal payment token fingerprint conflict for payment method %s', key)
      }
    }
  }
  return { census, ok: Object.values(census).every(count => count.failed === 0) }
}
