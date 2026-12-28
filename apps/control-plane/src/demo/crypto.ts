import { createHmac, hkdfSync, randomInt } from 'node:crypto'
import { hashToken, open, seal } from '../admin-auth/crypto.js'
import type { Keyring } from '../shared/keyring.js'

// Everything the demo hashes, signs or seals. Each purpose has its own key, derived from LIWAN_DEMO_SECRET, so a value made for one purpose
// never matches another.

const KEY_BYTES = 32
const BOX_KEY_ID = 'demo'
const CODE_DIGITS = 6

export type DemoKeys = { readonly email: Buffer; readonly address: Buffer; readonly code: Buffer; readonly status: Buffer; readonly box: Keyring }

export function demoKeys(secret: string): DemoKeys {
  const derive = (purpose: string) => Buffer.from(hkdfSync('sha256', secret, '', `liwan-demo:${purpose}`, KEY_BYTES))
  return {
    email: derive('email'), address: derive('address'), code: derive('code'), status: derive('status'),
    box: { currentId: BOX_KEY_ID, secrets: new Map([[BOX_KEY_ID, derive('box')]]) },
  }
}

const hmac = (key: Buffer, ...parts: (string | Buffer)[]): Buffer => {
  const mac = createHmac('sha256', key)
  for (const part of parts) mac.update(part)
  return mac.digest()
}

/** One key per exact address, lowercase: what a code belongs to. A `+tag` may be another person's mailbox, so it never opens what this one got. */
export const exactEmailKey = (keys: DemoKeys, email: string): Buffer => hmac(keys.email, email.toLowerCase())
/** One key per person, for the claims and the mail budget: without the +tag of the local part. A local part that starts with + is kept as it is. */
export function emailKey(keys: DemoKeys, email: string): Buffer {
  const at = email.lastIndexOf('@')
  const tag = email.indexOf('+')
  return exactEmailKey(keys, tag > 0 && tag < at ? email.slice(0, tag) + email.slice(at) : email)
}
/** `bucket` is the clientAddressBucket() of the visitor's address. */
export const addressKey = (keys: DemoKeys, bucket: string): Buffer => hmac(keys.address, bucket)
export const mobileKey = (keys: DemoKeys, mobile: string): Buffer => hmac(keys.email, 'mobile:', mobile)
/** Codes are bound to the request, channel and its exact normalized recipient. */
export const proofKey = (keys: DemoKeys, requestId: string, channel: 'email' | 'sms', recipient: string): Buffer =>
  hmac(keys.code, requestId, ':', channel, ':', recipient.toLowerCase())
export const newCode = (): string => String(randomInt(10 ** CODE_DIGITS)).padStart(CODE_DIGITS, '0')
export const codeDigest = (keys: DemoKeys, exactKey: Buffer, code: string): Buffer => hmac(keys.code, exactKey, code)
export const statusDigest = (keys: DemoKeys, statusSecret: string): Buffer => hmac(keys.status, statusSecret)
/** The token is 32 random bytes, so a plain digest is enough to look it up. */
export const enterTokenHash = (token: string): Buffer => Buffer.from(hashToken(token), 'hex')

/** What the effect returned for the demo's one user. */
export type EntryCredentials = { login: string; password: string; deviceToken: string }

const boxAad = (handoffId: string, part: 'credentials' | 'token'): Buffer => Buffer.from(`demo-handoff|${handoffId}|${part}`)

export const sealCredentials = (keys: DemoKeys, handoffId: string, credentials: EntryCredentials): Buffer =>
  seal(keys.box, Buffer.from(JSON.stringify(credentials)), boxAad(handoffId, 'credentials'))
export const openCredentials = (keys: DemoKeys, handoffId: string, box: Buffer): EntryCredentials =>
  JSON.parse(open(keys.box, box, boxAad(handoffId, 'credentials')).toString('utf8')) as EntryCredentials
export const sealEnterToken = (keys: DemoKeys, handoffId: string, token: string): Buffer =>
  seal(keys.box, Buffer.from(token), boxAad(handoffId, 'token'))
export const openEnterToken = (keys: DemoKeys, handoffId: string, box: Buffer): string =>
  open(keys.box, box, boxAad(handoffId, 'token')).toString('utf8')
