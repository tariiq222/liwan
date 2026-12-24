import { createPrivateKey, sign, type KeyObject } from 'node:crypto'
import { canonicalJson } from './canonical-json.js'
import {
  SUPPORT_ENTRY_SIGNING_PREFIX, SUPPORT_ENTRY_TTL_SECONDS, supportEntryClaimsSchema, supportEntryKeyIdSchema, supportEntryPayloadSchema,
  type SupportEntryClaims, type SupportEntryPayload,
} from './support-entry.js'

/** The DER header that turns a raw 32-byte Ed25519 seed into a PKCS #8 private key (RFC 8410). */
const PKCS8_ED25519_HEADER = Buffer.from('302e020100300506032b657004220420', 'hex')
const SEED_BYTES = 32

export type SupportEntrySignerSettings = {
  /** SUPPORT_ENTRY_SIGNING_KEY */
  key: string | undefined
  /** SUPPORT_ENTRY_SIGNING_KEY_ID */
  keyId: string | undefined
}
/** `now` is in Unix seconds and defaults to the clock. Claims outside the schema throw. */
export type SupportEntrySigner = (claims: SupportEntryClaims, now?: number) => { token: string; payload: SupportEntryPayload }

function readKey(key: string | undefined): KeyObject {
  if (!key) throw new Error('SUPPORT_ENTRY_SIGNING_KEY is missing')
  // A setting of another type is refused by name here: Node's own type error would print its value.
  const seed = typeof key === 'string' ? Buffer.from(key, 'base64url') : null
  if (seed?.length !== SEED_BYTES || seed.toString('base64url') !== key) {
    throw new Error('SUPPORT_ENTRY_SIGNING_KEY must be a raw 32-byte Ed25519 seed in base64url without padding')
  }
  return createPrivateKey({ key: Buffer.concat([PKCS8_ED25519_HEADER, seed]), format: 'der', type: 'pkcs8' })
}

function readKeyId(keyId: string | undefined): string {
  if (!keyId) throw new Error('SUPPORT_ENTRY_SIGNING_KEY_ID is missing')
  if (!supportEntryKeyIdSchema.safeParse(keyId).success) {
    throw new Error('SUPPORT_ENTRY_SIGNING_KEY_ID must be 1 to 32 letters, digits, "_" or "-"')
  }
  return keyId
}

/** The signer of support entry tokens (format: `./support-entry.ts`). Both settings are checked here, so a caller that
 * creates it at startup fails there; an error names the setting and never carries its value. */
export function createSupportEntrySigner(settings: SupportEntrySignerSettings): SupportEntrySigner {
  const key = readKey(settings.key)
  const keyId = readKeyId(settings.keyId)
  return (claims, now = Math.floor(Date.now() / 1000)) => {
    const payload = supportEntryPayloadSchema.parse({ ...supportEntryClaimsSchema.parse(claims), iat: now, exp: now + SUPPORT_ENTRY_TTL_SECONDS })
    const signed = `${keyId}.${Buffer.from(canonicalJson(payload), 'utf8').toString('base64url')}`
    const signature = sign(null, Buffer.from(SUPPORT_ENTRY_SIGNING_PREFIX + signed, 'utf8'), key)
    return { token: `${signed}.${signature.toString('base64url')}`, payload }
  }
}
