import { describe, expect, it } from 'vitest'
import { demoConfig, demoRegistryPathConfig } from '../../config.js'

const ring = (fill: string) => `k1:${fill.repeat(40)}`
const base = {
  LIWAN_DEMO_ENABLED: 'true', LIWAN_TENANCY_MODE: 'shared', LIWAN_SHARED_RUNTIME_CONFIG: '/srv/example/shared-runtime.json',
  LIWAN_DEMO_SECRET: 'synthetic-demo-secret-'.repeat(2), LIWAN_DEMO_CRM_URL: 'https://liwan.example.com/', LIWAN_DEMO_CRM_KEY: `liwan_sk_${'a'.repeat(43)}`,
}
const quoteKey = `liwan_sk_${'b'.repeat(43)}`
const refuses = (env: Record<string, string | undefined>, name: string) => {
  let message = ''
  try { demoConfig({ ...base, ...env }) } catch (error) { message = (error as Error).message }
  expect(message, JSON.stringify(env)).toContain(name)
  for (const value of Object.values(env)) if (value && value.length >= 16) expect(message).not.toContain(value)
}

describe('demo configuration', () => {
  it('is off unless enabled, and then reads no other key', () => {
    for (const enabled of [undefined, 'false']) expect(demoConfig({ LIWAN_DEMO_ENABLED: enabled, LIWAN_DEMO_SECRET: 'short', LIWAN_DEMO_CRM_URL: 'nonsense' })).toBeUndefined()
    for (const enabled of ['1', 'TRUE', 'yes', '']) refuses({ LIWAN_DEMO_ENABLED: enabled }, 'LIWAN_DEMO_ENABLED')
  })

  it('takes the defaults of an enabled demo', () => {
    expect(demoConfig(base)).toEqual({
      secret: base.LIWAN_DEMO_SECRET, maxConcurrent: 10, cooldownDays: 30, mailDailyLimit: 300, crmUrl: 'https://liwan.example.com', crmKey: base.LIWAN_DEMO_CRM_KEY,
    })
    expect(demoConfig({ ...base, LIWAN_DEMO_MAX_CONCURRENT: '50', LIWAN_DEMO_COOLDOWN_DAYS: '365', LIWAN_DEMO_MAIL_DAILY_LIMIT: '10000', LIWAN_DEMO_CRM_QUOTE_KEY: quoteKey }))
      .toMatchObject({ maxConcurrent: 50, cooldownDays: 365, mailDailyLimit: 10000, crmQuoteKey: quoteKey })
  })

  it('needs shared mode and its runtime config', () => {
    for (const env of [{ LIWAN_TENANCY_MODE: 'dedicated' }, { LIWAN_TENANCY_MODE: undefined }, { LIWAN_SHARED_RUNTIME_CONFIG: undefined }]) refuses(env, 'LIWAN_TENANCY_MODE=shared')
  })

  it('needs a secret of its own, of 32 bytes', () => {
    refuses({ LIWAN_DEMO_SECRET: undefined }, 'LIWAN_DEMO_SECRET')
    refuses({ LIWAN_DEMO_SECRET: 'x'.repeat(31) }, 'LIWAN_DEMO_SECRET')
    for (const name of ['CONTROL_SERVICE_KEY', 'CUSTOMER_COMMERCIAL_SERVICE_KEY', 'INTERNAL_EFFECT_KEY', 'LIWAN_EVENTS_SECRET', 'PLATFORM_SERVICE_KEY']) refuses({ [name]: base.LIWAN_DEMO_SECRET }, 'LIWAN_DEMO_SECRET')
    refuses({ ADMIN_SECRET_KEYS: ring('s'), ADMIN_SECRET_KEY_ID: 'k1', LIWAN_DEMO_SECRET: 's'.repeat(40) }, 'LIWAN_DEMO_SECRET')
    refuses({ PAYMENT_TOKEN_KEYS: ring('p'), PAYMENT_TOKEN_KEY_ID: 'k1', LIWAN_DEMO_SECRET: 'p'.repeat(40) }, 'LIWAN_DEMO_SECRET')
  })

  it('bounds the three numbers', () => {
    for (const [name, bad] of [['LIWAN_DEMO_MAX_CONCURRENT', ['0', '51', '1.5', 'ten']], ['LIWAN_DEMO_COOLDOWN_DAYS', ['0', '366']], ['LIWAN_DEMO_MAIL_DAILY_LIMIT', ['0', '10001', '-1']]] as const)
      for (const value of bad) refuses({ [name]: value }, name)
  })

  it('needs the workspace URL and integration secret keys that are distinct', () => {
    refuses({ LIWAN_DEMO_CRM_URL: undefined }, 'LIWAN_DEMO_CRM_URL')
    refuses({ LIWAN_DEMO_CRM_URL: 'http://liwan.example.com' }, 'LIWAN_DEMO_CRM_URL')
    refuses({ LIWAN_DEMO_CRM_URL: 'https://user:password@liwan.example.com' }, 'LIWAN_DEMO_CRM_URL')
    refuses({ LIWAN_DEMO_CRM_KEY: undefined }, 'LIWAN_DEMO_CRM_KEY')
    refuses({ LIWAN_DEMO_CRM_KEY: `liwan_pk_${'a'.repeat(43)}` }, 'LIWAN_DEMO_CRM_KEY')
    refuses({ LIWAN_BILLING_SOURCE_KEY: base.LIWAN_DEMO_CRM_KEY }, 'LIWAN_DEMO_CRM_KEY')
    refuses({ LIWAN_DEMO_CRM_QUOTE_KEY: 'not-a-key' }, 'LIWAN_DEMO_CRM_QUOTE_KEY')
    refuses({ LIWAN_DEMO_CRM_QUOTE_KEY: base.LIWAN_DEMO_CRM_KEY }, 'LIWAN_DEMO_CRM_QUOTE_KEY')
  })

  it('takes an absolute registry path, whether the demo is enabled or not', () => {
    for (const LIWAN_DEMO_ENABLED of ['true', undefined]) {
      expect(demoRegistryPathConfig({ LIWAN_DEMO_ENABLED, LIWAN_DEMO_REGISTRY_PATH: '/srv/example/registry.json' })).toBe('/srv/example/registry.json')
      expect(() => demoRegistryPathConfig({ LIWAN_DEMO_ENABLED, LIWAN_DEMO_REGISTRY_PATH: 'relative/registry.json' })).toThrow('LIWAN_DEMO_REGISTRY_PATH must be an absolute path')
    }
    for (const LIWAN_DEMO_REGISTRY_PATH of [undefined, '']) expect(demoRegistryPathConfig({ LIWAN_DEMO_REGISTRY_PATH })).toBeUndefined()
  })
})
