import { createHash, createHmac } from 'node:crypto'
import { boxKeyId, open, seal } from '../admin-auth/crypto.js'
import type { PoolClient } from 'pg'
import { paymentTokenKeyring } from '../config.js'
import type { Keyring } from '../shared/keyring.js'

export const paymentTokenAad = (methodId: string): Buffer => Buffer.from(`payment-token|method:${methodId}`)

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

export function sealPaymentToken(ring: Keyring, methodId: string, token: string): { box: Buffer; fingerprint: Buffer } {
  if (!token) throw new Error('payment token is empty')
  const plain = Buffer.from(token)
  return {
    box: seal(ring, plain, paymentTokenAad(methodId)),
    fingerprint: paymentTokenFingerprint(ring.secrets.get(ring.currentId)!, plain),
  }
}

export class PaymentTokenUnreadable extends Error {
  constructor(readonly keyId: string | null) { super('saved payment token could not be opened') }
}

export class PaymentTokenKeyUnavailable extends Error {
  readonly code = 'payment_token_key_unavailable'
  constructor(readonly methodId: string, readonly keyId: string) { super('restore the named payment token key before retrying') }
}

export function openPaymentToken(methodId: string, box: Buffer): string {
  const ring = paymentTokenKeyring(process.env)
  let keyId: string
  try { keyId = boxKeyId(box) } catch { throw new PaymentTokenUnreadable(null) }
  if (!ring.secrets.has(keyId)) throw new PaymentTokenKeyUnavailable(methodId, keyId)
  try { return open(ring, box, paymentTokenAad(methodId)).toString('utf8') }
  catch { throw new PaymentTokenUnreadable(keyId) }
}
