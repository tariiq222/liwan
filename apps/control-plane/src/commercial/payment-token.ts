import { createHash, createHmac } from 'node:crypto'
import { boxKeyId, open, seal } from '../admin-auth/crypto.js'
import type { PoolClient } from 'pg'
import { paymentTokenKeyring } from '../config.js'
import type { Keyring } from '../shared/keyring.js'

export const paymentTokenAad = (methodId: string): Buffer => Buffer.from(`payment-token|method:${methodId}`)
export const TOKEN_DELETE_KIND = 'payment_token.delete'
/** Separate from saved-card boxes; stripping payload.token never changes the row id. */
export const tokenDeletionAad = (outboxId: string): Buffer => Buffer.from(`payment-token|outbox:${outboxId}`)

/** An observer of pg_locks could correlate a guessed token. This relies on provider token entropy, which the opaque-token adapter does not verify. */
export const paymentTokenLockKey = (token: string): string => createHash('sha256').update('payment-token-lock\0').update(token).digest().readBigInt64BE().toString()

/** Use the shared mode before taking any row lock; the database trigger also fences non-cooperating SQL writers. */
export async function lockPaymentTokenWrites(client: PoolClient, mode: 'shared' | 'exclusive' = 'shared'): Promise<void> {
  const lock = mode === 'shared' ? 'pg_advisory_xact_lock_shared' : 'pg_advisory_xact_lock'
  await client.query(`SELECT ${lock}(1414482756, 1)`) // payment_methods_token_write_fence in the sealing migration
}

export function paymentTokenFingerprint(secret: Buffer, plain: Buffer | string): Buffer {
  return createHmac('sha256', secret).update('payment-token-fingerprint\0').update(plain).digest()
}

function tokenBytes(token: string): Buffer {
  if (!token) throw new Error('payment token is empty')
  return Buffer.from(token)
}

export function sealPaymentToken(ring: Keyring, methodId: string, token: string): { box: Buffer; fingerprint: Buffer } {
  const plain = tokenBytes(token)
  return {
    box: seal(ring, plain, paymentTokenAad(methodId)),
    fingerprint: paymentTokenFingerprint(ring.secrets.get(ring.currentId)!, plain),
  }
}

export const encodeTokenDeletionBox = (box: Buffer) => ({ box: box.toString('base64') })

/** The wrapper distinguishes sealed boxes from legacy strings. Preserve only canonical base64 with a complete envelope. */
export function decodeTokenDeletionBox(token: unknown): Buffer | null {
  if (!token || typeof token !== 'object' || !('box' in token) || Object.keys(token).length !== 1 || typeof token.box !== 'string') return null
  const box = Buffer.from(token.box, 'base64')
  if (box.toString('base64') !== token.box) return null
  try { boxKeyId(box, true) } catch { return null }
  return box
}

export function sealTokenDeletion(ring: Keyring, outboxId: string, token: string) {
  return encodeTokenDeletionBox(seal(ring, tokenBytes(token), tokenDeletionAad(outboxId)))
}

export class PaymentTokenUnreadable extends Error {
  readonly code = 'payment_token_unreadable'
  constructor(readonly keyId: string | null) { super('payment token could not be opened') }
}

export class PaymentTokenKeyUnavailable extends Error {
  readonly code = 'payment_token_key_unavailable'
  constructor(readonly rowId: string, readonly keyId: string) { super('restore the named payment token key before retrying') }
}

function openPaymentTokenBox(ring: Keyring, rowId: string, box: Buffer, aad: Buffer): string {
  let keyId: string
  try { keyId = boxKeyId(box) } catch { throw new PaymentTokenUnreadable(null) }
  if (!ring.secrets.has(keyId)) throw new PaymentTokenKeyUnavailable(rowId, keyId)
  try { return open(ring, box, aad).toString('utf8') }
  catch { throw new PaymentTokenUnreadable(keyId) }
}

export function openPaymentToken(methodId: string, box: Buffer): string {
  return openPaymentTokenBox(paymentTokenKeyring(process.env), methodId, box, paymentTokenAad(methodId))
}

export function openTokenDeletion(outboxId: string, token: unknown, ring = paymentTokenKeyring(process.env)): string {
  const box = decodeTokenDeletionBox(token)
  if (!box) throw new PaymentTokenUnreadable(null)
  return openPaymentTokenBox(ring, outboxId, box, tokenDeletionAad(outboxId))
}
