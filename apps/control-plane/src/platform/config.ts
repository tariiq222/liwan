import { BlockList, isIP } from 'node:net'
import { createPrivateKey, createPublicKey } from 'node:crypto'
import { createSupportEntrySigner, type SupportEntrySigner } from '@liwan/commercial-contracts/support-entry/server'
import { EFFECT_ISSUER } from '../shared/internal-effect-protocol.js'
import { parseKeyring } from '../shared/keyring.js'

/** The platform API is the Liwan instance's channel into the control plane: its own issuer and key, and the addresses it may call from (required where the API is served in production). */
export type PlatformConfig = { issuer: string; key: string; allowlist?: BlockList; supportEntrySigner?: SupportEntrySigner }

const ISSUER = /^[a-zA-Z0-9._-]{1,128}$/
const MIN_KEY_BYTES = 32

/** Off (undefined) when both variables are unset; exactly one set, or any value that could weaken the separation of keys and issuers, is a refusal that names the variable and never its value. */
export function platformConfig(env: Record<string, string | undefined>): PlatformConfig | undefined {
  const supportEntrySigner = supportSignerConfig(env)
  const issuer = env.PLATFORM_SERVICE_ISSUER?.trim()
  const key = env.PLATFORM_SERVICE_KEY
  if (!issuer && !key) return undefined
  if (!issuer || !key) throw new Error('PLATFORM_SERVICE_ISSUER and PLATFORM_SERVICE_KEY must be set together')
  if (!ISSUER.test(issuer)) throw new Error('PLATFORM_SERVICE_ISSUER must match [a-zA-Z0-9._-]{1,128}')
  if (issuer === env.CONTROL_INSTALLATION_ID || issuer === env.CUSTOMER_COMMERCIAL_ISSUER || issuer === EFFECT_ISSUER) throw new Error('PLATFORM_SERVICE_ISSUER must be distinct from every other issuer')
  if (Buffer.byteLength(key) < MIN_KEY_BYTES) throw new Error(`PLATFORM_SERVICE_KEY must contain at least ${MIN_KEY_BYTES} bytes`)
  if (reservedSecrets(env).some(other => other.equals(Buffer.from(key)))) throw new Error('PLATFORM_SERVICE_KEY must be distinct from every other key')
  const allowlist = allowlistOf(env.PLATFORM_API_ALLOWED_ADDRESSES)
  return { issuer, key, ...(allowlist ? { allowlist } : {}), ...(supportEntrySigner ? { supportEntrySigner } : {}) }
}

/** Every secret the platform key must not equal: the other service keys and the secrets of the admin and payment rings. */
function reservedSecrets(env: Record<string, string | undefined>): Buffer[] {
  const keys = [env.CONTROL_SERVICE_KEY, env.CUSTOMER_COMMERCIAL_SERVICE_KEY, env.INTERNAL_EFFECT_KEY].filter((key): key is string => !!key).map(key => Buffer.from(key))
  const rings = [{ keys: 'ADMIN_SECRET_KEYS', currentId: 'ADMIN_SECRET_KEY_ID' }, { keys: 'PAYMENT_TOKEN_KEYS', currentId: 'PAYMENT_TOKEN_KEY_ID' }]
    .flatMap(names => [...(parseKeyring(env, names)?.secrets.values() ?? [])])
  return [...keys, ...rings]
}

type AllowlistEntry = { address: string; family: 'ipv4' | 'ipv6'; bits?: number }

/** The entries of `PLATFORM_API_ALLOWED_ADDRESSES`, each an address with an optional CIDR prefix; a list of only commas and spaces has none. */
function allowlistEntries(value: string | undefined): AllowlistEntry[] {
  return (value ?? '').split(',').map(entry => entry.trim()).filter(Boolean).map(entry => {
    const [address, prefix, ...rest] = entry.split('/')
    const family = isIP(address ?? '')
    const bits = prefix === undefined ? undefined : /^\d{1,3}$/.test(prefix) ? Number(prefix) : NaN
    if (!family || rest.length || (bits !== undefined && !(bits <= (family === 4 ? 32 : 128)))) throw new Error('PLATFORM_API_ALLOWED_ADDRESSES must list IPv4 or IPv6 addresses or CIDR ranges')
    return { address: address!, family: family === 4 ? 'ipv4' : 'ipv6', ...(bits === undefined ? {} : { bits }) }
  })
}

/** A /0 range, or an IPv6 range that holds all of ::ffff:0:0/96: an IPv4 caller matches an IPv4-mapped range, so it lets every IPv4 address in. */
function isOpenRange({ address, family, bits }: AllowlistEntry): boolean {
  if (bits === undefined) return false
  if (bits === 0) return true
  if (family !== 'ipv6' || bits > 96) return false
  const range = new BlockList()
  range.addSubnet(address, bits, family)
  return range.check('::ffff:0:0', family)
}

/** The control API alone calls this, after `platformConfig` accepted the entries: in production it serves the platform API only with an allowlist that holds no open range. The CLI and the workers read the same environment and are not refused. A release refuses the same list before it stops anything (`platform_allowlist_problem` in deploy/release/release.py): change both together. */
export function requireProductionAllowlist(platform: PlatformConfig | undefined, env: Record<string, string | undefined>): void {
  if (env.NODE_ENV !== 'production' || !platform) return
  const entries = allowlistEntries(env.PLATFORM_API_ALLOWED_ADDRESSES)
  if (!entries.length) throw new Error('PLATFORM_API_ALLOWED_ADDRESSES is required in production when the platform API is on')
  if (entries.some(isOpenRange)) throw new Error('PLATFORM_API_ALLOWED_ADDRESSES must not list a /0 range or an IPv6 range that holds every IPv4-mapped address in production')
}

/** `PLATFORM_API_ALLOWED_ADDRESSES`: comma-separated IPv4 or IPv6 addresses or CIDR ranges. Without an entry any address may try, and the signature decides. */
function allowlistOf(value: string | undefined): BlockList | undefined {
  const entries = allowlistEntries(value)
  if (!entries.length) return undefined
  const list = new BlockList()
  for (const { address, family, bits } of entries) {
    if (bits === undefined) list.addAddress(address, family)
    else list.addSubnet(address, bits, family)
  }
  return list
}

/** The socket address of the caller, never a forwarded header. An IPv4 address that arrives mapped into IPv6 is checked as IPv4. Without an allowlist every address passes. */
export function platformAddressAllowed(config: PlatformConfig, remoteAddress: string | undefined): boolean {
  if (!config.allowlist) return true
  const address = remoteAddress?.replace(/%.*$/, '').replace(/^::ffff:(?=\d+\.\d+\.\d+\.\d+$)/i, '')
  const family = isIP(address ?? '')
  return family !== 0 && config.allowlist.check(address!, family === 4 ? 'ipv4' : 'ipv6')
}

/** A deployment may omit support entry entirely, but may never configure the published fixture key or a test key id. */
function supportSignerConfig(env: Record<string, string | undefined>): SupportEntrySigner | undefined {
  const key = env.SUPPORT_ENTRY_SIGNING_KEY, keyId = env.SUPPORT_ENTRY_SIGNING_KEY_ID
  if (key === undefined && keyId === undefined) return undefined
  const signer = createSupportEntrySigner({ key, keyId })
  if (keyId!.startsWith('test-')) throw new Error('SUPPORT_ENTRY_SIGNING_KEY_ID must not identify a test key')
  const privateKey = createPrivateKey({ key: Buffer.concat([Buffer.from('302e020100300506032b657004220420', 'hex'), Buffer.from(key!, 'base64url')]), format: 'der', type: 'pkcs8' })
  if (createPublicKey(privateKey).export({ format: 'jwk' }).x === 'KU1RwJo9y_Qkrx28M0uaV4bmXkNtMf8LWbGjgU4ncys') throw new Error('SUPPORT_ENTRY_SIGNING_KEY must not be the published test key')
  return signer
}
