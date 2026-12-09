import { createCipheriv, createDecipheriv, createHash, randomBytes } from 'node:crypto'
import { KEY_ID, type Keyring } from '../shared/keyring.js'

export const newToken = (): string => randomBytes(32).toString('base64url')
export const hashToken = (token: string): string => createHash('sha256').update(token).digest('hex')
const boxKey = (secret: Buffer) => createHash('sha256').update(secret).digest()
const IV_BYTES = 12
const TAG_BYTES = 16
/** What a sealed TOTP secret is bound to: opening it for another account fails, so a box cannot be replayed across accounts. */
export const totpBoxAad = (accountId: number): Buffer => Buffer.from(`totp|account:${accountId}`)

/**
 * A sealed box is `len(1) ‖ key_id ‖ iv(12) ‖ tag(16) ‖ body`. The id is only the selector of the key to try; whether the box is genuine
 * still comes from AES-GCM under that key and the store's AAD.
 */
export function boxKeyId(box: Buffer, requireBody = false): string {
  const length = box[0] ?? 0
  const id = box.subarray(1, 1 + length).toString('latin1')
  if (!KEY_ID.test(id) || box.length < 1 + length + IV_BYTES + TAG_BYTES + Number(requireBody)) throw new Error('sealed box malformed')
  return id
}
export function seal(ring: Keyring, plain: Buffer, aad: Buffer): Buffer {
  const iv = randomBytes(IV_BYTES)
  const cipher = createCipheriv('aes-256-gcm', boxKey(ring.secrets.get(ring.currentId)!), iv, { authTagLength: TAG_BYTES })
  cipher.setAAD(aad)
  const body = Buffer.concat([cipher.update(plain), cipher.final()])
  return Buffer.concat([Buffer.from([ring.currentId.length]), Buffer.from(ring.currentId, 'latin1'), iv, cipher.getAuthTag(), body])
}
export function open(ring: Keyring, box: Buffer, aad: Buffer): Buffer {
  const keyId = boxKeyId(box)
  const secret = ring.secrets.get(keyId)
  if (!secret) {
    console.error('[control-plane] sealed box names key id %s, which is not in the ring', keyId)
    throw new Error('sealed box names a key id outside the ring')
  }
  const start = 1 + keyId.length
  const decipher = createDecipheriv('aes-256-gcm', boxKey(secret), box.subarray(start, start + IV_BYTES), { authTagLength: TAG_BYTES })
  decipher.setAAD(aad)
  decipher.setAuthTag(box.subarray(start + IV_BYTES, start + IV_BYTES + TAG_BYTES))
  return Buffer.concat([decipher.update(box.subarray(start + IV_BYTES + TAG_BYTES)), decipher.final()])
}
const B32 = 'abcdefghijklmnopqrstuvwxyz234567'
export function base32(bytes: Buffer): string {
  let bits = 0, value = 0, out = ''
  for (const byte of bytes) { value = (value << 8) | byte; bits += 8; while (bits >= 5) { out += B32[(value >>> (bits - 5)) & 31]; bits -= 5 } }
  if (bits > 0) out += B32[(value << (5 - bits)) & 31]
  return out
}
export function newRecoveryCodes(): string[] {
  const codes = new Set<string>()
  while (codes.size < 10) { const raw = base32(randomBytes(8)).slice(0, 12); codes.add(`${raw.slice(0, 4)}-${raw.slice(4, 8)}-${raw.slice(8, 12)}`) }
  return [...codes]
}
