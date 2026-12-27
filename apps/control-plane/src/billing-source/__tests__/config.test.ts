import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mailAdapterFromEnv } from '../../commercial/mail-adapter.js'
import { billingSourceConfig, foundingConfig, liwanEventsConfig } from '../../config.js'
import type { BillingSourceMapping } from '../mapping.js'

const loadMapping = vi.hoisted(() => vi.fn())
vi.mock('../mapping.js', () => ({ loadMapping }))

const KEY = `liwan_sk_${'k'.repeat(43)}`
const SOURCE = 'https://liwan.example.com'
const MAPPING_PATH = '/srv/liwan/control/config/billing-source-mapping.json'
const MAPPING = { version: 1 } as unknown as BillingSourceMapping
const ON = { LIWAN_SOURCE_URL: SOURCE, LIWAN_BILLING_SOURCE_MAPPING: MAPPING_PATH }
const config = (env: Record<string, string | undefined>) => billingSourceConfig(env)
/** Runs the config and returns its error message, which must never carry the value of a variable. */
function failure(env: Record<string, string | undefined>): string {
  try { config(env) } catch (error) {
    const message = (error as Error).message
    for (const [name, value] of Object.entries(env)) if (value && /KEY|SECRET/.test(name)) expect(message).not.toContain(value)
    return message
  }
  throw new Error('expected a configuration error')
}

beforeEach(() => { loadMapping.mockReset().mockReturnValue(MAPPING) })

describe('billingSourceConfig', () => {
  it('is off when the mapping and the key are unset or empty, and reads no file', () => {
    expect(config({})).toBeUndefined()
    expect(config({ LIWAN_SOURCE_URL: SOURCE, LIWAN_BILLING_SOURCE_MAPPING: '', LIWAN_BILLING_SOURCE_KEY: '' })).toBeUndefined()
    expect(config({ LIWAN_BILLING_SOURCE_PULL_INTERVAL_SEC: 'nonsense' })).toBeUndefined()
    expect(loadMapping).not.toHaveBeenCalled()
  })
  it('reads the mapping file and the normalized source URL with the defaults, for the control API without a key', () => {
    expect(config({ ...ON, LIWAN_SOURCE_URL: 'https://Liwan.Example.com/base/' })).toEqual({ sourceUrl: 'https://liwan.example.com/base', mapping: MAPPING, pullIntervalMs: 300_000, alertAfterMs: 1_800_000 })
    expect(loadMapping).toHaveBeenCalledWith(MAPPING_PATH)
  })
  it('keeps the key for the shared worker', () => {
    expect(config({ ...ON, LIWAN_BILLING_SOURCE_KEY: KEY })).toMatchObject({ key: KEY, mapping: MAPPING })
  })
  it('reads the pull interval and the alert delay in their units, inside their bounds', () => {
    expect(config({ ...ON, LIWAN_BILLING_SOURCE_PULL_INTERVAL_SEC: '60', LIWAN_BILLING_SOURCE_ALERT_AFTER_MIN: '1440' })).toMatchObject({ pullIntervalMs: 60_000, alertAfterMs: 86_400_000 })
    expect(config({ ...ON, LIWAN_BILLING_SOURCE_PULL_INTERVAL_SEC: '3600', LIWAN_BILLING_SOURCE_ALERT_AFTER_MIN: '5' })).toMatchObject({ pullIntervalMs: 3_600_000, alertAfterMs: 300_000 })
    for (const value of ['59', '3601', '0', '-5', '1.5', 'abc', ' 300']) expect(failure({ ...ON, LIWAN_BILLING_SOURCE_PULL_INTERVAL_SEC: value })).toMatch(/^LIWAN_BILLING_SOURCE_PULL_INTERVAL_SEC must be an integer from 60 to 3600/)
    for (const value of ['4', '1441', 'x']) expect(failure({ ...ON, LIWAN_BILLING_SOURCE_ALERT_AFTER_MIN: value })).toMatch(/^LIWAN_BILLING_SOURCE_ALERT_AFTER_MIN must be an integer from 5 to 1440/)
  })
  it('reads the paid-invoices cutoff as an instant, and leaves its absence to requireInvoiceCutoff', () => {
    expect(config({ ...ON, LIWAN_BILLING_SOURCE_INVOICES_FROM: '2026-12-24T00:00:00Z' })).toMatchObject({ invoicesFrom: new Date('2026-12-24T00:00:00Z') })
    for (const value of [undefined, '']) expect(config({ ...ON, LIWAN_BILLING_SOURCE_INVOICES_FROM: value })).not.toHaveProperty('invoicesFrom')
  })
  it('refuses a cutoff that is not a real UTC timestamp, naming the variable and never the value', () => {
    for (const value of ['2026-12-24', '2026-12-24T00:00:00', '2026-12-24T00:00:00+03:00', '2026-02-30T00:00:00Z', '2026-12-24T25:00:00Z', ' 2026-12-24T00:00:00Z', 'yesterday']) {
      const message = failure({ ...ON, LIWAN_BILLING_SOURCE_INVOICES_FROM: value })
      expect(message).toMatch(/^LIWAN_BILLING_SOURCE_INVOICES_FROM must be a real UTC timestamp/)
      expect(message).not.toContain(value)
    }
  })
  it('requires the source URL, and the mapping when a key is set', () => {
    expect(failure({ LIWAN_BILLING_SOURCE_MAPPING: MAPPING_PATH })).toMatch(/^LIWAN_SOURCE_URL is required/)
    expect(failure({ LIWAN_SOURCE_URL: SOURCE, LIWAN_BILLING_SOURCE_KEY: KEY })).toMatch(/^LIWAN_BILLING_SOURCE_MAPPING is required/)
  })
  it('refuses a relative mapping path, and names the variable when the file does not parse', () => {
    expect(failure({ ...ON, LIWAN_BILLING_SOURCE_MAPPING: 'mapping.json' })).toMatch(/^LIWAN_BILLING_SOURCE_MAPPING must be an absolute path/)
    loadMapping.mockImplementation(() => { throw new Error('billing source mapping is invalid at products.APP-CRM.kind') })
    expect(failure(ON)).toBe('LIWAN_BILLING_SOURCE_MAPPING: billing source mapping is invalid at products.APP-CRM.kind')
  })
  it('refuses a source URL that is not https, has credentials, a query or a fragment', () => {
    for (const url of ['http://liwan.example.com', 'not a url', 'https://user:pass@liwan.example.com', 'https://liwan.example.com/?a=1', 'https://liwan.example.com/#top']) expect(failure({ ...ON, LIWAN_SOURCE_URL: url })).toMatch(/^LIWAN_SOURCE_URL must be/)
  })
  it('refuses a key that is publishable, malformed, or equal to another secret of the process', () => {
    expect(failure({ ...ON, LIWAN_BILLING_SOURCE_KEY: `liwan_pk_${'k'.repeat(43)}` })).toMatch(/^LIWAN_BILLING_SOURCE_KEY must be a secret key/)
    for (const key of ['liwan_sk_short', `liwan_sk_${'k'.repeat(44)}`, `liwan_sk_${'k'.repeat(42)}!`, KEY.slice(1), ` ${KEY}`, 'k'.repeat(52)]) expect(failure({ ...ON, LIWAN_BILLING_SOURCE_KEY: key })).toMatch(/^LIWAN_BILLING_SOURCE_KEY must be an integration secret key/)
    for (const other of ['CONTROL_SERVICE_KEY', 'CUSTOMER_COMMERCIAL_SERVICE_KEY', 'INTERNAL_EFFECT_KEY', 'LIWAN_EVENTS_SECRET']) {
      expect(failure({ ...ON, LIWAN_BILLING_SOURCE_KEY: KEY, [other]: KEY })).toMatch(/must be distinct from every service key and from LIWAN_EVENTS_SECRET/)
    }
  })
})

describe('liwanEventsConfig beside the billing source key', () => {
  it('is valid without the events secret on the worker, where the key is set', () => {
    expect(liwanEventsConfig({ LIWAN_SOURCE_URL: SOURCE, LIWAN_BILLING_SOURCE_KEY: KEY })).toBeUndefined()
  })
  it('still refuses a source URL alone when no key is set', () => {
    expect(() => liwanEventsConfig({ LIWAN_SOURCE_URL: SOURCE })).toThrow(/^LIWAN_EVENTS_SECRET is required/)
    expect(() => liwanEventsConfig({ LIWAN_SOURCE_URL: SOURCE, LIWAN_BILLING_SOURCE_KEY: '' })).toThrow(/^LIWAN_EVENTS_SECRET is required/)
  })
  it('still keeps the events link when both of its keys are set', () => {
    const secret = `whsec_${'s'.repeat(43)}`
    expect(liwanEventsConfig({ LIWAN_EVENTS_SECRET: secret, LIWAN_SOURCE_URL: SOURCE, LIWAN_BILLING_SOURCE_KEY: KEY })).toEqual({ secret, sourceUrl: SOURCE })
  })
})

describe('foundingConfig', () => {
  const FOUNDING = {
    LIWAN_FOUNDING_ENABLED: 'true', LIWAN_SUPPORT_ACCOUNT_NAME: 'فريق ليوان', LIWAN_SUPPORT_ACCOUNT_LOGIN: 'team@liwan.example.com',
    ...ON, LIWAN_BILLING_SOURCE_KEY: KEY, LIWAN_TENANCY_MODE: 'shared', LIWAN_SHARED_RUNTIME_CONFIG: '/srv/shared-runtime.json', LIWAN_TENANT_REGISTRY_PATH: '/srv/registry.json',
    LIWAN_MAIL_SMTP_HOST: 'smtp.example.com', LIWAN_MAIL_SMTP_PORT: '587', LIWAN_MAIL_FROM: 'no-reply@example.com', LIWAN_PAYMENT_RETURN_ORIGINS: 'https://*.example.com',
  }
  /** The refusal names exactly the variable at fault and carries no value of the environment. */
  const refuses = (over: Record<string, string | undefined>, name: string) => {
    let message = ''
    try { foundingConfig({ ...FOUNDING, ...over }) } catch (error) { message = (error as Error).message }
    expect(message).toMatch(new RegExp(`^${name} `))
    for (const value of Object.values({ ...FOUNDING, ...over })) if (value && !['true', 'false', 'shared', 'smtp'].includes(value)) expect(message).not.toContain(value)
  }

  it('is off when the flag is unset or false, and then reads no other variable', () => {
    expect(foundingConfig({})).toBeUndefined()
    for (const LIWAN_FOUNDING_ENABLED of [undefined, 'false']) expect(foundingConfig({ LIWAN_FOUNDING_ENABLED, LIWAN_SUPPORT_ACCOUNT_LOGIN: 'NOT A LOGIN' })).toBeUndefined()
  })
  it('gives the team account when everything a founded workspace needs is there', () => {
    expect(foundingConfig(FOUNDING)).toEqual({ supportAccount: { name: 'فريق ليوان', login: 'team@liwan.example.com' } })
  })
  it('refuses any other value of the flag', () => {
    for (const LIWAN_FOUNDING_ENABLED of ['', '1', 'yes', 'TRUE', 'true\t']) refuses({ LIWAN_FOUNDING_ENABLED }, 'LIWAN_FOUNDING_ENABLED')
  })
  it.each(['LIWAN_BILLING_SOURCE_MAPPING', 'LIWAN_BILLING_SOURCE_KEY', 'LIWAN_SHARED_RUNTIME_CONFIG', 'LIWAN_TENANT_REGISTRY_PATH', 'LIWAN_TENANCY_MODE',
    'LIWAN_MAIL_SMTP_HOST', 'LIWAN_MAIL_SMTP_PORT', 'LIWAN_MAIL_FROM', 'LIWAN_PAYMENT_RETURN_ORIGINS', 'LIWAN_SUPPORT_ACCOUNT_NAME', 'LIWAN_SUPPORT_ACCOUNT_LOGIN'])('refuses a missing or empty %s', name => {
    for (const value of [undefined, '']) refuses({ [name]: value }, name)
  })
  it('refuses a tenancy other than shared', () => { refuses({ LIWAN_TENANCY_MODE: 'dedicated' }, 'LIWAN_TENANCY_MODE') })
  it('refuses a team name that is blank, over 120 characters or holds a control character', () => {
    for (const LIWAN_SUPPORT_ACCOUNT_NAME of ['   ', 'ن'.repeat(121), 'Liwan\nteam', 'Liwan\u007f']) refuses({ LIWAN_SUPPORT_ACCOUNT_NAME }, 'LIWAN_SUPPORT_ACCOUNT_NAME')
    expect(foundingConfig({ ...FOUNDING, LIWAN_SUPPORT_ACCOUNT_NAME: 'ن'.repeat(120) })).toBeDefined()
  })
  it('refuses a team login that is not a lower-case email of at most 100 characters', () => {
    const LONG = `${'a'.repeat(89)}@example.com`
    for (const LIWAN_SUPPORT_ACCOUNT_LOGIN of ['team', 'Team@example.com', 'team@example', ' team@example.com', 'team@example.com\n', 'a b@example.com', LONG]) refuses({ LIWAN_SUPPORT_ACCOUNT_LOGIN }, 'LIWAN_SUPPORT_ACCOUNT_LOGIN')
    expect(foundingConfig({ ...FOUNDING, LIWAN_SUPPORT_ACCOUNT_LOGIN: LONG.slice(1) })).toBeDefined()
  })
  it('refuses return origins that hold no origin, and a disabled mail', () => {
    refuses({ LIWAN_PAYMENT_RETURN_ORIGINS: ' , ' }, 'LIWAN_PAYMENT_RETURN_ORIGINS')
    refuses({ LIWAN_MAIL_MODE: 'disabled' }, 'LIWAN_MAIL_MODE')
  })
  it('refuses every mail setting the mail adapter refuses', () => {
    const cases: [Record<string, string | undefined>, string][] = [
      [{ LIWAN_MAIL_MODE: 'sendmail' }, 'LIWAN_MAIL_MODE'], [{ LIWAN_MAIL_MODE: '' }, 'LIWAN_MAIL_MODE'], [{ LIWAN_MAIL_SMTP_HOST: undefined }, 'LIWAN_MAIL_SMTP_HOST'], [{ LIWAN_MAIL_FROM: '' }, 'LIWAN_MAIL_FROM'],
      [{ LIWAN_MAIL_SMTP_PORT: '0' }, 'LIWAN_MAIL_SMTP_PORT'], [{ LIWAN_MAIL_SMTP_PORT: '65536' }, 'LIWAN_MAIL_SMTP_PORT'], [{ LIWAN_MAIL_SMTP_PORT: 'smtps' }, 'LIWAN_MAIL_SMTP_PORT'],
      [{ LIWAN_MAIL_SMTP_USER: 'mailer' }, 'LIWAN_MAIL_SMTP_USER'], [{ LIWAN_MAIL_SMTP_PASSWORD: 'synthetic-password' }, 'LIWAN_MAIL_SMTP_USER'],
    ]
    for (const [over, name] of cases) {
      expect(() => mailAdapterFromEnv({ ...FOUNDING, ...over })).toThrow('mail_not_configured')
      refuses(over, name)
    }
    const complete = { ...FOUNDING, LIWAN_MAIL_MODE: 'smtp', LIWAN_MAIL_SMTP_USER: 'mailer', LIWAN_MAIL_SMTP_PASSWORD: 'synthetic-password' }
    expect(() => mailAdapterFromEnv(complete)).not.toThrow()
    expect(foundingConfig(complete)).toBeDefined()
  })
})
