import { readFileSync } from 'node:fs'
import { isAbsolute } from 'node:path'
import { normalizeEmail } from './admin-auth/accounts.js'
import { parseKeyring, type Keyring } from './shared/keyring.js'
import { utcTimestampSchema } from './events/envelope.js'
import { isSupportAccountLogin, isSupportAccountName } from './billing-source/founding-profile.js'
import type { SupportAccount } from './shared/founding-payload.js'
import { loadMapping, type BillingSourceMapping } from './billing-source/mapping.js'
import { platformConfig, type PlatformConfig } from './platform/config.js'
import type { DemoSettings } from './demo/settings.js'

export type AdminConfig = { keyring: Keyring; rpId: string; origin: string; rpName: 'LiwanOS'; /** Development only: the one account the dev sign-in routes may open. */ devLoginEmail?: string }

export type Config = {
  admin?: AdminConfig
  customerCommercialIssuer?: string
  customerCommercialServiceKey?: string
  /** The Liwan instance's identity for the platform API (`/v1/platform/*`); unset: the namespace answers 404. */
  platform?: PlatformConfig
  sharedRuntimeConfigPath?: string
  /** The disposable 24-hour demo (src/demo); unset: its six routes answer 404 and no new demo starts. */
  demo?: DemoSettings
  /** `LIWAN_DEMO_REGISTRY_PATH`: where the shared worker publishes the demo hosts. Read also while the demo is off, so a demo still running
   *  is taken out of the file that serves it. Unset: `<stateDir>/demo-registry/registry.json` of the shared runtime. */
  demoRegistryPath?: string
  /** `LIWAN_TENANT_STORAGE_ENABLED=true`: the shared worker gives each SaaS tenant its own object-storage bucket and key (tenant_storage_effect). Unset: nothing runs. */
  tenantStorageEnabled?: true
  /** Authenticated internal channel between control-api (caller) and control-worker (executor) for the admin password effect. */
  internalEffect?: { key: string; url?: string; ca?: Buffer; host?: string; port?: number; tls?: { key: Buffer; cert: Buffer } }
  /** The owner address that is told about each "contact us" request from the marketing site; unset turns the public contact route off. */
  contactNotifyEmail?: string
  /** The Liwan instance whose signed events POST /v1/liwan/events accepts (src/events); unset turns the route off (404). */
  liwanEvents?: { secret: string; sourceUrl: string }
  /** The Liwan instance as a billing source (src/billing-source): its mapping file and, for the shared worker only, the integration key it pulls and writes back with. Unset: nothing of it runs. `invoicesFrom` is read through `requireInvoiceCutoff`. */
  billingSource?: { sourceUrl: string; mapping: BillingSourceMapping; key?: string; pullIntervalMs: number; alertAfterMs: number; invoicesFrom?: Date }
  /** A live subscription of the billing source creates its customer's workspace by itself (`LIWAN_FOUNDING_ENABLED`, the shared worker only). Unset: nothing is founded. */
  founding?: { supportAccount: SupportAccount }
  installationId: string
  key: string
  inventoryPath: string
  managedInventoryPath?: string
  tenantRegistryPath?: string
  /** Operator-owned read-only mount of projected backup evidence. */
  backupReportDir?: string
  /** Where the platform AI provider file for the shared AI service is written (spec 2026-11-04 §6.13); unset: the choice is stored but not delivered. */
  aiPlatformProviderPath?: string
  stateDir: string
  repositoryRoot: string
  python: string
  /** The unix socket of the effect gate (`LIWAN_EFFECT_SOCKET`); unset runs the gate as a child process (local stack, tests). */
  effectSocket?: string
  /** The unix socket of the network instance of the gate (`LIWAN_EFFECT_NETWORK_SOCKET`): the off-site and telephony purges go there and never to `effectSocket`. */
  effectNetworkSocket?: string
  /** The unix socket of the backup instance of the gate (`LIWAN_BACKUP_SOCKET`), which runs one workspace's capture; unset: no on-demand backup is available. */
  backupSocket?: string
  invokeAdapter?: (invocation: import('./worker.js').OperatorInvocation) => Promise<{ code: number; receipt: Record<string, unknown> }>
}

const NETWORK_EFFECT_SECRET = /^(?:LIWAN_BACKUP_S3_PRUNE_|LIWAN_TELEPHONY_(?:ADMIN_TOKEN|AGENT_URL)$)/

export function getConfig(): Config & { paymentTokenKeyring: Keyring; databaseUrl: string; host: string; port: number; tls?: { key: Buffer; cert: Buffer } } {
  const required = (name: string) => { const value = process.env[name]; if (!value) throw new Error(`${name} is required`); return value }
  // The owner's URL belongs to control-migrate alone; a service that sees it could migrate or reshape the schema.
  if (process.env.CONTROL_MIGRATION_DATABASE_URL) throw new Error('CONTROL_MIGRATION_DATABASE_URL belongs to control-migrate and must not be set for a service')
  // The secrets of the off-site and telephony purges belong to the network effect gate (/etc/liwan/effect-network.env). A service that holds one
  // could run what the gate exists to keep out of its reach, so a host that still has them in an old env file stops here, by name, never by value.
  const heldNetworkSecret = Object.keys(process.env).find(name => NETWORK_EFFECT_SECRET.test(name) && process.env[name])
  if (heldNetworkSecret) throw new Error(`${heldNetworkSecret} belongs to the network effect gate and must not be set for a service`)
  const installationId = required('CONTROL_INSTALLATION_ID')
  const key = required('CONTROL_SERVICE_KEY')
  if (Buffer.byteLength(key) < 32) throw new Error('CONTROL_SERVICE_KEY must contain at least 32 bytes')
  const customerCommercialIssuer = process.env.CUSTOMER_COMMERCIAL_ISSUER
  const customerCommercialServiceKey = process.env.CUSTOMER_COMMERCIAL_SERVICE_KEY
  if (customerCommercialServiceKey && (Buffer.byteLength(customerCommercialServiceKey) < 32 || customerCommercialServiceKey === key)) throw new Error('CUSTOMER_COMMERCIAL_SERVICE_KEY must be distinct and contain at least 32 bytes')
  if (customerCommercialIssuer && customerCommercialIssuer === installationId) throw new Error('CUSTOMER_COMMERCIAL_ISSUER must be distinct from vendor issuer')
  const internalEffect = internalEffectConfig(key, customerCommercialServiceKey)
  const admin = adminConfig(process.env)
  const platform = platformConfig(process.env)
  const tokenRing = paymentTokenKeyring(process.env)
  const contactNotifyEmail = contactNotifyEmailConfig(process.env)
  const liwanEvents = liwanEventsConfig(process.env)
  const billingSource = billingSourceConfig(process.env)
  const founding = foundingConfig(process.env)
  const demo = demoConfig(process.env)
  const demoRegistryPath = demoRegistryPathConfig(process.env)
  const inventoryPath = required('LIWAN_CLI_INVENTORY')
  const managedInventoryPath = process.env.LIWAN_MANAGED_INVENTORY
  const sharedRuntimeConfigPath = process.env.LIWAN_SHARED_RUNTIME_CONFIG
  const tenantRegistryPath = process.env.LIWAN_TENANT_REGISTRY_PATH
  const backupReportDir = process.env.LIWAN_BACKUP_REPORT_DIR
  const aiPlatformProviderPath = process.env.LIWAN_AI_PLATFORM_PROVIDER_PATH
  const effectSocket = process.env.LIWAN_EFFECT_SOCKET
  const effectNetworkSocket = process.env.LIWAN_EFFECT_NETWORK_SOCKET
  const backupSocket = process.env.LIWAN_BACKUP_SOCKET
  const stateDir = required('LIWAN_CLI_STATE_DIR')
  const repositoryRoot = required('LIWAN_REPOSITORY_ROOT')
  for (const path of [inventoryPath, managedInventoryPath, tenantRegistryPath, backupReportDir, aiPlatformProviderPath, sharedRuntimeConfigPath, effectSocket, effectNetworkSocket, backupSocket, stateDir, repositoryRoot]) if (path && !isAbsolute(path)) throw new Error('operator paths must be absolute')
  const host = process.env.CONTROL_HOST ?? '127.0.0.1'
  const port = Number(process.env.CONTROL_PORT ?? '4179')
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('invalid CONTROL_PORT')
  const tlsKey = process.env.CONTROL_TLS_KEY
  const tlsCert = process.env.CONTROL_TLS_CERT
  if (!isLoopbackHost(host) && (!tlsKey || !tlsCert)) throw new Error('HTTPS is required outside loopback')
  return { installationId, key, paymentTokenKeyring: tokenRing, ...(contactNotifyEmail ? { contactNotifyEmail } : {}), ...(liwanEvents ? { liwanEvents } : {}), ...(billingSource ? { billingSource } : {}), ...(founding ? { founding } : {}), ...(demo ? { demo } : {}), ...(demoRegistryPath ? { demoRegistryPath } : {}), customerCommercialIssuer, customerCommercialServiceKey, ...(platform ? { platform } : {}), ...(sharedRuntimeConfigPath ? { sharedRuntimeConfigPath } : {}), ...(process.env.LIWAN_TENANT_STORAGE_ENABLED === 'true' ? { tenantStorageEnabled: true as const } : {}), ...(internalEffect ? { internalEffect } : {}), ...(admin ? { admin } : {}), inventoryPath, managedInventoryPath, ...(backupReportDir ? { backupReportDir } : {}), ...(tenantRegistryPath ? { tenantRegistryPath } : {}), ...(aiPlatformProviderPath ? { aiPlatformProviderPath } : {}), ...(effectSocket ? { effectSocket } : {}), ...(effectNetworkSocket ? { effectNetworkSocket } : {}), ...(backupSocket ? { backupSocket } : {}), stateDir, repositoryRoot, python: process.env.LIWAN_CLI_PYTHON ?? 'python3', databaseUrl: required('CONTROL_DATABASE_URL'), host, port,
    tls: tlsKey && tlsCert ? { key: readFileSync(tlsKey), cert: readFileSync(tlsCert) } : undefined }
}

/** One plain address; a list or a display name would send the owner's mail somewhere unexpected. */
export function contactNotifyEmailConfig(env: Record<string, string | undefined>): string | undefined {
  const value = env.CONTACT_NOTIFY_EMAIL?.trim()
  if (!value) return undefined
  if (!/^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$/.test(value)) throw new Error('CONTACT_NOTIFY_EMAIL must be a single email address')
  return value
}

/** The endpoint secret the Liwan instance showed when the endpoint was created, and the instance's base URL. Both or neither:
 * one alone is a half-configured link. Errors name the key, never its value. */
export function liwanEventsConfig(env: Record<string, string | undefined>): Config['liwanEvents'] {
  const secret = env.LIWAN_EVENTS_SECRET
  const sourceUrl = env.LIWAN_SOURCE_URL
  if (!secret && !sourceUrl) return undefined
  // The shared worker's side of the link: it pulls and writes back with the integration key and receives no event.
  if (!secret && env.LIWAN_BILLING_SOURCE_KEY) return undefined
  if (!secret) throw new Error('LIWAN_EVENTS_SECRET is required when LIWAN_SOURCE_URL is set')
  if (!sourceUrl) throw new Error('LIWAN_SOURCE_URL is required when LIWAN_EVENTS_SECRET is set')
  if (!/^whsec_[A-Za-z0-9_-]{43}$/.test(secret)) throw new Error('LIWAN_EVENTS_SECRET must be the endpoint secret the Liwan instance showed: whsec_ followed by 43 URL-safe characters')
  const serviceKeys = [env.CONTROL_SERVICE_KEY, env.CUSTOMER_COMMERCIAL_SERVICE_KEY, env.INTERNAL_EFFECT_KEY]
  if (serviceKeys.includes(secret)) throw new Error('LIWAN_EVENTS_SECRET must be distinct from every service key')
  return { secret, sourceUrl: liwanSourceUrl(sourceUrl, 'LIWAN_SOURCE_URL') }
}

const INTEGRATION_SECRET_KEY = /^liwan_sk_[A-Za-z0-9_-]{43}$/

/** The Liwan instance as a billing source. Unset (no mapping and no key) turns every part of it off. The key belongs to the shared worker
 * alone, so the control API sets only the mapping. Errors name the variable, never a value of a key. */
export function billingSourceConfig(env: Record<string, string | undefined>): Config['billingSource'] {
  const mappingPath = env.LIWAN_BILLING_SOURCE_MAPPING
  const key = env.LIWAN_BILLING_SOURCE_KEY
  if (!mappingPath && !key) return undefined
  if (!mappingPath) throw new Error('LIWAN_BILLING_SOURCE_MAPPING is required when LIWAN_BILLING_SOURCE_KEY is set')
  if (!isAbsolute(mappingPath)) throw new Error('LIWAN_BILLING_SOURCE_MAPPING must be an absolute path')
  if (!env.LIWAN_SOURCE_URL) throw new Error('LIWAN_SOURCE_URL is required when LIWAN_BILLING_SOURCE_MAPPING is set')
  if (key) billingSourceKey(env, key)
  const pullIntervalMs = integerSetting(env, 'LIWAN_BILLING_SOURCE_PULL_INTERVAL_SEC', 60, 3600, 300) * 1000
  const alertAfterMs = integerSetting(env, 'LIWAN_BILLING_SOURCE_ALERT_AFTER_MIN', 5, 1440, 30) * 60_000
  const invoicesFrom = invoiceCutoff(env)
  let mapping: BillingSourceMapping
  try { mapping = loadMapping(mappingPath) } catch (error) { throw new Error(`LIWAN_BILLING_SOURCE_MAPPING: ${(error as Error).message}`) }
  return { sourceUrl: liwanSourceUrl(env.LIWAN_SOURCE_URL, 'LIWAN_SOURCE_URL'), mapping, ...(key ? { key } : {}), pullIntervalMs, alertAfterMs, ...(invoicesFrom ? { invoicesFrom } : {}) }
}

/** `LIWAN_BILLING_SOURCE_INVOICES_FROM`: a paid invoice announced before this instant never credits a pack by itself. */
function invoiceCutoff(env: Record<string, string | undefined>): Date | undefined {
  const value = env.LIWAN_BILLING_SOURCE_INVOICES_FROM
  if (!value) return undefined
  if (!utcTimestampSchema.safeParse(value).success) throw new Error('LIWAN_BILLING_SOURCE_INVOICES_FROM must be a real UTC timestamp ending in Z (YYYY-MM-DDTHH:MM:SSZ)')
  return new Date(value)
}

/** The cutoff, for every process that applies paid invoices: the control API and the shared worker, which refuse to start without it. It has no default.
 * The CLI reads the same environment and applies none, so `billingSourceConfig` leaves its absence to this check. */
export function requireInvoiceCutoff(billingSource: NonNullable<Config['billingSource']>): Date {
  if (!billingSource.invoicesFrom) throw new Error('LIWAN_BILLING_SOURCE_INVOICES_FROM is required when LIWAN_BILLING_SOURCE_MAPPING is set')
  return billingSource.invoicesFrom
}

/** What a worker needs before it may found a workspace: the source it founds from, and the shared runtime it builds on. */
const FOUNDING_REQUIRES = ['LIWAN_BILLING_SOURCE_MAPPING', 'LIWAN_BILLING_SOURCE_KEY', 'LIWAN_SHARED_RUNTIME_CONFIG', 'LIWAN_TENANT_REGISTRY_PATH'] as const

/** Founding from a subscription, off unless LIWAN_FOUNDING_ENABLED is exactly `true` (the other keys are then not read). Errors name the variable,
 * never its value. */
export function foundingConfig(env: Record<string, string | undefined>): Config['founding'] {
  const enabled = env.LIWAN_FOUNDING_ENABLED
  if (enabled === undefined || enabled === 'false') return undefined
  if (enabled !== 'true') throw new Error('LIWAN_FOUNDING_ENABLED must be true or false')
  const missing = FOUNDING_REQUIRES.find(name => !env[name])
  if (missing) throw new Error(`${missing} is required when LIWAN_FOUNDING_ENABLED is true`)
  if (env.LIWAN_TENANCY_MODE !== 'shared') throw new Error('LIWAN_TENANCY_MODE must be shared when LIWAN_FOUNDING_ENABLED is true')
  requireInvitationMail(env)
  const name = env.LIWAN_SUPPORT_ACCOUNT_NAME ?? ''
  if (!isSupportAccountName(name)) throw new Error('LIWAN_SUPPORT_ACCOUNT_NAME must be a name of 1 to 120 characters without a control character')
  const login = env.LIWAN_SUPPORT_ACCOUNT_LOGIN ?? ''
  if (!isSupportAccountLogin(login)) throw new Error('LIWAN_SUPPORT_ACCOUNT_LOGIN must be a lower-case email address of at most 100 characters')
  return { supportAccount: { name, login } }
}

/** A founded workspace is reached only through its mailed invitation. The rules of `mailAdapterFromEnv`, which this module cannot import (the
 * adapter's modules import this one), and at least one origin to link to; a disabled mail sends nothing. */
function requireInvitationMail(env: Record<string, string | undefined>): void {
  const suffix = 'when LIWAN_FOUNDING_ENABLED is true'
  if ((env.LIWAN_MAIL_MODE ?? 'smtp') !== 'smtp') throw new Error(`LIWAN_MAIL_MODE must be smtp ${suffix}`)
  const missing = (['LIWAN_MAIL_SMTP_HOST', 'LIWAN_MAIL_SMTP_PORT', 'LIWAN_MAIL_FROM'] as const).find(name => !env[name])
  if (missing) throw new Error(`${missing} is required ${suffix}`)
  integerSetting(env, 'LIWAN_MAIL_SMTP_PORT', 1, 65535, 0)
  if (!env.LIWAN_MAIL_SMTP_USER !== !env.LIWAN_MAIL_SMTP_PASSWORD) throw new Error(`LIWAN_MAIL_SMTP_USER and LIWAN_MAIL_SMTP_PASSWORD must be set together ${suffix}`)
  if (!(env.LIWAN_PAYMENT_RETURN_ORIGINS ?? '').split(',').some(origin => origin.trim())) throw new Error(`LIWAN_PAYMENT_RETURN_ORIGINS is required ${suffix}`)
}

/** Every other secret a process of the control plane may hold, as bytes. */
function otherSecrets(env: Record<string, string | undefined>): Buffer[] {
  const keys = [env.CONTROL_SERVICE_KEY, env.CUSTOMER_COMMERCIAL_SERVICE_KEY, env.INTERNAL_EFFECT_KEY, env.LIWAN_EVENTS_SECRET, env.PLATFORM_SERVICE_KEY]
  const rings = [parseKeyring(env, { keys: 'ADMIN_SECRET_KEYS', currentId: 'ADMIN_SECRET_KEY_ID' }), parseKeyring(env, { keys: 'PAYMENT_TOKEN_KEYS', currentId: 'PAYMENT_TOKEN_KEY_ID' })]
  return [...keys.filter((key): key is string => !!key).map(key => Buffer.from(key)), ...rings.flatMap(ring => [...ring?.secrets.values() ?? []])]
}

/** The disposable demo, off unless LIWAN_DEMO_ENABLED is exactly `true` (the other keys are then not read). Errors name the key, never its value. */
export function demoConfig(env: Record<string, string | undefined>): DemoSettings | undefined {
  const enabled = env.LIWAN_DEMO_ENABLED
  if (enabled === undefined || enabled === 'false') return undefined
  if (enabled !== 'true') throw new Error('LIWAN_DEMO_ENABLED must be true or false')
  if (env.LIWAN_TENANCY_MODE !== 'shared' || !env.LIWAN_SHARED_RUNTIME_CONFIG) throw new Error('LIWAN_DEMO_ENABLED=true requires LIWAN_TENANCY_MODE=shared and LIWAN_SHARED_RUNTIME_CONFIG')
  const reserved = otherSecrets(env)
  const taken = (value: string, ...more: (string | undefined)[]) =>
    [...reserved, ...more.filter((other): other is string => !!other).map(other => Buffer.from(other))].some(other => other.equals(Buffer.from(value)))
  const secret = env.LIWAN_DEMO_SECRET ?? ''
  if (Buffer.byteLength(secret) < 32) throw new Error('LIWAN_DEMO_SECRET must contain at least 32 bytes')
  if (taken(secret)) throw new Error('LIWAN_DEMO_SECRET must be distinct from every other key and ring secret')
  const integrationKey = (name: string, ...more: string[]) => {
    const value = env[name] ?? ''
    if (!INTEGRATION_SECRET_KEY.test(value)) throw new Error(`${name} must be an integration secret key: liwan_sk_ followed by 43 URL-safe characters`)
    if (taken(value, secret, env.LIWAN_BILLING_SOURCE_KEY, ...more)) throw new Error(`${name} must be distinct from every other secret`)
    return value
  }
  const crmKey = integrationKey('LIWAN_DEMO_CRM_KEY')
  const crmQuoteKey = env.LIWAN_DEMO_CRM_QUOTE_KEY ? integrationKey('LIWAN_DEMO_CRM_QUOTE_KEY', crmKey) : undefined
  if (!env.LIWAN_DEMO_CRM_URL) throw new Error('LIWAN_DEMO_CRM_URL is required when LIWAN_DEMO_ENABLED is true')
  return {
    secret,
    maxConcurrent: integerSetting(env, 'LIWAN_DEMO_MAX_CONCURRENT', 1, 50, 10),
    cooldownDays: integerSetting(env, 'LIWAN_DEMO_COOLDOWN_DAYS', 1, 365, 30),
    mailDailyLimit: integerSetting(env, 'LIWAN_DEMO_MAIL_DAILY_LIMIT', 1, 10_000, 300),
    crmUrl: liwanSourceUrl(env.LIWAN_DEMO_CRM_URL, 'LIWAN_DEMO_CRM_URL'),
    crmKey,
    ...(crmQuoteKey ? { crmQuoteKey } : {}),
  }
}

export function demoRegistryPathConfig(env: Record<string, string | undefined>): string | undefined {
  const path = env.LIWAN_DEMO_REGISTRY_PATH
  if (!path) return undefined
  if (!isAbsolute(path)) throw new Error('LIWAN_DEMO_REGISTRY_PATH must be an absolute path')
  return path
}

/** A secret integration key (`liwan_sk_`), never a publishable one and never a value another secret of this process already uses. */
function billingSourceKey(env: Record<string, string | undefined>, key: string): void {
  if (key.startsWith('liwan_pk_')) throw new Error('LIWAN_BILLING_SOURCE_KEY must be a secret key (liwan_sk_), not a publishable one (liwan_pk_)')
  if (!INTEGRATION_SECRET_KEY.test(key)) throw new Error('LIWAN_BILLING_SOURCE_KEY must be an integration secret key: liwan_sk_ followed by 43 URL-safe characters')
  const others = [env.CONTROL_SERVICE_KEY, env.CUSTOMER_COMMERCIAL_SERVICE_KEY, env.INTERNAL_EFFECT_KEY, env.LIWAN_EVENTS_SECRET]
  if (others.includes(key)) throw new Error('LIWAN_BILLING_SOURCE_KEY must be distinct from every service key and from LIWAN_EVENTS_SECRET')
}

function integerSetting(env: Record<string, string | undefined>, name: string, min: number, max: number, fallback: number): number {
  const value = env[name]
  if (value === undefined || value === '') return fallback
  const number = Number(value)
  if (!/^\d+$/.test(value) || number < min || number > max) throw new Error(`${name} must be an integer from ${min} to ${max}`)
  return number
}

/** An https base URL (http only on this machine) without credentials, query or fragment, kept without a trailing slash. */
function liwanSourceUrl(value: string, name: string): string {
  const invalid = () => new Error(`${name} must be an https URL (http only on a loopback host) without credentials, query or fragment`)
  let url: URL
  try { url = new URL(value) } catch { throw invalid() }
  const loopbackHttp = url.protocol === 'http:' && isLoopbackHost(url.hostname)
  if ((url.protocol !== 'https:' && !loopbackHttp) || url.username || url.password || /[?#]/.test(value)) throw invalid()
  return `${url.origin}${url.pathname.replace(/\/+$/, '')}`
}

/** Vendor admin sign-in is off without ADMIN_SECRET_KEYS. Every secret of its ring must be its own key, never a service key. */
export function adminConfig(env: Record<string, string | undefined>): AdminConfig | undefined {
  const keyring = parseKeyring(env, { keys: 'ADMIN_SECRET_KEYS', currentId: 'ADMIN_SECRET_KEY_ID' })
  if (!keyring) return undefined
  const serviceKeys = [env.CONTROL_SERVICE_KEY, env.CUSTOMER_COMMERCIAL_SERVICE_KEY, env.INTERNAL_EFFECT_KEY]
  for (const secret of keyring.secrets.values()) if (serviceKeys.some(other => other && Buffer.from(other).equals(secret))) throw new Error('ADMIN_SECRET_KEYS must be distinct from every service key')
  const rpId = env.ADMIN_RP_ID ?? ''
  if (!/^[a-z0-9.-]{1,253}$/.test(rpId)) throw new Error('ADMIN_RP_ID is required')
  let origin: URL
  try { origin = new URL(env.ADMIN_ORIGIN ?? '') } catch { throw new Error('ADMIN_ORIGIN is required') }
  const loopback = rpId === 'localhost' && origin.hostname === 'localhost'
  if (origin.hostname !== rpId || (origin.protocol !== 'https:' && !(loopback && origin.protocol === 'http:')) || origin.pathname !== '/' || origin.search) throw new Error('ADMIN_ORIGIN must be the https origin of ADMIN_RP_ID')
  const devLoginEmail = devLoginEmailConfig(env, origin)
  return { keyring, rpId, origin: origin.origin, rpName: 'LiwanOS', ...(devLoginEmail ? { devLoginEmail } : {}) }
}

/** The payment ring is independent of the admin ring and the service keys. */
export function paymentTokenKeyring(env: Record<string, string | undefined>): Keyring {
  const keyring = parseKeyring(env, { keys: 'PAYMENT_TOKEN_KEYS', currentId: 'PAYMENT_TOKEN_KEY_ID' })
  if (!keyring) throw new Error('PAYMENT_TOKEN_KEYS and PAYMENT_TOKEN_KEY_ID are required')
  const adminRing = parseKeyring(env, { keys: 'ADMIN_SECRET_KEYS', currentId: 'ADMIN_SECRET_KEY_ID' })
  const otherKeys = [env.CONTROL_SERVICE_KEY, env.CUSTOMER_COMMERCIAL_SERVICE_KEY, env.INTERNAL_EFFECT_KEY]
    .filter((key): key is string => !!key).map(key => Buffer.from(key))
  const reserved = [...otherKeys, ...(adminRing?.secrets.values() ?? [])]
  if ([...keyring.secrets.values()].some(key => reserved.some(other => key.equals(other)))) throw new Error('PAYMENT_TOKEN_KEYS must be distinct from admin and service keys')
  return keyring
}

/** A host name or address of this machine (a bracketed IPv6 literal from a URL is accepted). */
export const isLoopbackHost = (host: string): boolean => ['127.0.0.1', '::1', 'localhost'].includes(host.replace(/^\[(.*)\]$/, '$1'))

/** The developer sign-in skips every credential, so it exists only for a loopback http origin on a loopback bind outside production. */
function devLoginEmailConfig(env: Record<string, string | undefined>, origin: URL): string | undefined {
  if (!env.ADMIN_DEV_LOGIN_EMAIL) return undefined
  // adminConfig lets an http origin through only for localhost, so the protocol alone makes it loopback.
  if (origin.protocol !== 'http:') throw new Error('ADMIN_DEV_LOGIN_EMAIL requires an http loopback ADMIN_ORIGIN')
  if (!isLoopbackHost(env.CONTROL_HOST ?? '127.0.0.1')) throw new Error('ADMIN_DEV_LOGIN_EMAIL requires a loopback CONTROL_HOST')
  if (env.NODE_ENV === 'production') throw new Error('ADMIN_DEV_LOGIN_EMAIL is not allowed when NODE_ENV is production')
  try { return normalizeEmail(env.ADMIN_DEV_LOGIN_EMAIL) } catch { throw new Error('ADMIN_DEV_LOGIN_EMAIL must be an email address') }
}

/** The key makes the channel exist; it must be its own secret so a leaked vendor or customer key cannot call it.
 * Caller side needs URL+CA, executor side needs HOST+TLS key+cert; TLS is never optional. Unset key = channel off. */
function internalEffectConfig(controlKey: string, customerKey: string | undefined): Config['internalEffect'] {
  const key = process.env.INTERNAL_EFFECT_KEY
  if (!key) return undefined
  if (Buffer.byteLength(key) < 32 || key === controlKey || key === customerKey) throw new Error('INTERNAL_EFFECT_KEY must be distinct and contain at least 32 bytes')
  const url = process.env.INTERNAL_EFFECT_URL
  const caPath = process.env.INTERNAL_EFFECT_CA
  const host = process.env.INTERNAL_EFFECT_HOST
  const tlsKey = process.env.INTERNAL_EFFECT_TLS_KEY
  const tlsCert = process.env.INTERNAL_EFFECT_TLS_CERT
  const result: NonNullable<Config['internalEffect']> = { key }
  if (url || caPath) {
    if (!url || !caPath || !isAbsolute(caPath) || new URL(url).protocol !== 'https:') throw new Error('INTERNAL_EFFECT_URL must be https and requires an absolute INTERNAL_EFFECT_CA')
    result.url = url
    result.ca = readFileSync(caPath)
  }
  if (host) {
    const port = Number(process.env.INTERNAL_EFFECT_PORT ?? '4188')
    if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('invalid INTERNAL_EFFECT_PORT')
    if (!tlsKey || !tlsCert || !isAbsolute(tlsKey) || !isAbsolute(tlsCert)) throw new Error('HTTPS is required for INTERNAL_EFFECT_HOST')
    result.host = host
    result.port = port
    result.tls = { key: readFileSync(tlsKey), cert: readFileSync(tlsCert) }
  }
  return result
}
