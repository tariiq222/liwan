import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { getConfig } from '../../config.js'
import { platformAddressAllowed, platformConfig, requireProductionAllowlist } from '../config.js'
import { EFFECT_ISSUER } from '../../shared/internal-effect-protocol.js'

const secret = () => randomBytes(32).toString('hex')
const base = () => ({ PLATFORM_SERVICE_ISSUER: 'liwan-instance', PLATFORM_SERVICE_KEY: secret() })
/** The variables getConfig requires, with throwaway values. */
const serviceEnv = () => ({
  CONTROL_INSTALLATION_ID: 'vendor-config-test', CONTROL_SERVICE_KEY: secret(), PAYMENT_TOKEN_KEYS: `p1:${secret()}`, PAYMENT_TOKEN_KEY_ID: 'p1',
  LIWAN_CLI_INVENTORY: '/tmp/inventory.json', LIWAN_CLI_STATE_DIR: '/tmp/state', LIWAN_REPOSITORY_ROOT: '/tmp/repository', CONTROL_DATABASE_URL: 'postgres://localhost/unused',
})

describe('platform configuration', () => {
  it('is off when both variables are unset or empty', () => {
    expect(platformConfig({})).toBeUndefined()
    expect(platformConfig({ PLATFORM_SERVICE_ISSUER: '', PLATFORM_SERVICE_KEY: '' })).toBeUndefined()
  })

  it('refuses exactly one of the two, naming the variables and never a value', () => {
    const env = base()
    expect(() => platformConfig({ PLATFORM_SERVICE_ISSUER: env.PLATFORM_SERVICE_ISSUER })).toThrow(/PLATFORM_SERVICE_ISSUER and PLATFORM_SERVICE_KEY/)
    expect(() => platformConfig({ PLATFORM_SERVICE_KEY: env.PLATFORM_SERVICE_KEY })).toThrow(/PLATFORM_SERVICE_ISSUER and PLATFORM_SERVICE_KEY/)
  })

  it('accepts a valid pair', () => {
    const env = base()
    expect(platformConfig(env)).toEqual({ issuer: 'liwan-instance', key: env.PLATFORM_SERVICE_KEY })
  })

  it('refuses a short key without printing it', () => {
    const env = { ...base(), PLATFORM_SERVICE_KEY: 'short-key' }
    expect(() => platformConfig(env)).toThrow(/PLATFORM_SERVICE_KEY must contain at least 32 bytes/)
    expect(() => platformConfig(env)).not.toThrow(/short-key/)
  })

  it('refuses a key equal to any other service key or to a secret of the admin or payment ring', () => {
    const other = secret()
    for (const name of ['CONTROL_SERVICE_KEY', 'CUSTOMER_COMMERCIAL_SERVICE_KEY', 'INTERNAL_EFFECT_KEY']) {
      expect(() => platformConfig({ ...base(), PLATFORM_SERVICE_KEY: other, [name]: other })).toThrow(/distinct from every other key/)
    }
    expect(() => platformConfig({ ...base(), PLATFORM_SERVICE_KEY: other, ADMIN_SECRET_KEYS: `a1:${secret()},a2:${other}`, ADMIN_SECRET_KEY_ID: 'a1' })).toThrow(/distinct from every other key/)
    expect(() => platformConfig({ ...base(), PLATFORM_SERVICE_KEY: other, PAYMENT_TOKEN_KEYS: `p1:${other}`, PAYMENT_TOKEN_KEY_ID: 'p1' })).toThrow(/distinct from every other key/)
    expect(platformConfig({ ...base(), CONTROL_SERVICE_KEY: secret(), ADMIN_SECRET_KEYS: `a1:${secret()}`, ADMIN_SECRET_KEY_ID: 'a1', PAYMENT_TOKEN_KEYS: `p1:${secret()}`, PAYMENT_TOKEN_KEY_ID: 'p1' })).toBeDefined()
  })

  it('refuses an issuer that is another issuer or not a plain name', () => {
    expect(() => platformConfig({ ...base(), CONTROL_INSTALLATION_ID: 'liwan-instance' })).toThrow(/PLATFORM_SERVICE_ISSUER must be distinct/)
    expect(() => platformConfig({ ...base(), CUSTOMER_COMMERCIAL_ISSUER: 'liwan-instance' })).toThrow(/PLATFORM_SERVICE_ISSUER must be distinct/)
    expect(() => platformConfig({ ...base(), PLATFORM_SERVICE_ISSUER: EFFECT_ISSUER })).toThrow(/PLATFORM_SERVICE_ISSUER must be distinct/)
    expect(() => platformConfig({ ...base(), PLATFORM_SERVICE_ISSUER: 'bad issuer!' })).toThrow(/PLATFORM_SERVICE_ISSUER must match/)
  })

  it.each(['nonsense', '10.0.0.0/33', '10.0.0.1/', '::1/129', '10.0.0.1/8/8', '10.0.0.1/-1', '10.0.0.1,,not-an-address'])('refuses the allowlist entry %s without printing it', entry => {
    const attempt = () => platformConfig({ ...base(), PLATFORM_API_ALLOWED_ADDRESSES: entry })
    expect(attempt).toThrow(/PLATFORM_API_ALLOWED_ADDRESSES must list/)
    expect(attempt).not.toThrow(entry)
  })
})

describe('platform caller address', () => {
  const config = (addresses?: string) => platformConfig({ ...base(), ...(addresses ? { PLATFORM_API_ALLOWED_ADDRESSES: addresses } : {}) })!

  it('lets every address through without an allowlist, and treats an empty list as none', () => {
    expect(platformAddressAllowed(config(), '203.0.113.9')).toBe(true)
    expect(platformAddressAllowed(config(' , '), undefined)).toBe(true)
  })

  it('accepts addresses and CIDR ranges of both families', () => {
    const allowed = config('10.0.0.0/8, 192.0.2.7, 2001:db8::/32, ::1')
    for (const address of ['10.1.2.3', '192.0.2.7', '2001:db8::5', '::1']) expect(platformAddressAllowed(allowed, address), address).toBe(true)
    for (const address of ['11.0.0.1', '192.0.2.8', '2001:db9::1', '::2']) expect(platformAddressAllowed(allowed, address), address).toBe(false)
  })

  it('checks an IPv4 address that arrives mapped into IPv6 as IPv4, and drops a zone id', () => {
    const allowed = config('10.0.0.0/8, fe80::/10')
    expect(platformAddressAllowed(allowed, '::ffff:10.1.2.3')).toBe(true)
    expect(platformAddressAllowed(allowed, '::ffff:192.0.2.1')).toBe(false)
    expect(platformAddressAllowed(allowed, 'fe80::1%en0')).toBe(true)
  })

  it('refuses a missing or malformed socket address when there is an allowlist', () => {
    const allowed = config('10.0.0.0/8')
    expect(platformAddressAllowed(allowed, undefined)).toBe(false)
    expect(platformAddressAllowed(allowed, 'not-an-address')).toBe(false)
  })
})

describe('platform allowlist in production', () => {
  /** The check as the control API runs it: on what platformConfig made of the same environment. */
  const start = (values: Record<string, string | undefined>) => {
    const env = { NODE_ENV: 'production', ...values }
    return () => requireProductionAllowlist(platformConfig(env), env)
  }

  it.each([undefined, '', ' , ,'])('refuses the missing or empty list %j, naming the variable', list => {
    expect(start({ ...base(), PLATFORM_API_ALLOWED_ADDRESSES: list })).toThrow(/PLATFORM_API_ALLOWED_ADDRESSES is required in production/)
  })

  it.each(['0.0.0.0/0', '::/0', '10.0.0.0/00', '192.0.2.7/000', '10.0.0.0/8, ::/0, 192.0.2.7', '::ffff:0:0/96', '0:0:0:0:0:ffff:0:0/96', '::/1', '::/8', '::/80', '10.0.0.0/8, ::/8'])('refuses the open range in %s without printing an entry', list => {
    const attempt = start({ ...base(), PLATFORM_API_ALLOWED_ADDRESSES: list })
    expect(attempt).toThrow(/PLATFORM_API_ALLOWED_ADDRESSES must not list a \/0 range or an IPv6 range/)
    for (const entry of list.split(',')) expect(attempt).not.toThrow(entry.trim())
  })

  it.each(['10.0.0.0/8', '172.16.0.0/12, 192.168.0.0/16, fd00::/8', '192.0.2.7, ::1', '10.0.0.0/10, 2001:db8::/120', 'fd00::/8, 2001:db8::/32', '::ffff:10.0.0.0/104', '::ffff:0:0/97', '::/81'])('accepts the list %s', list => {
    expect(start({ ...base(), PLATFORM_API_ALLOWED_ADDRESSES: list })).not.toThrow()
  })

  it('requires nothing while the issuer and key are unset', () => {
    expect(start({})).not.toThrow()
    expect(start({ PLATFORM_API_ALLOWED_ADDRESSES: '0.0.0.0/0' })).not.toThrow()
  })

  it.each([undefined, 'development', 'test'])('leaves the allowlist optional when NODE_ENV is %s', mode => {
    for (const list of [undefined, ' , ', '0.0.0.0/0, ::/0', '::ffff:0:0/96']) expect(start({ ...base(), NODE_ENV: mode, PLATFORM_API_ALLOWED_ADDRESSES: list })).not.toThrow()
  })
})

describe('platform allowlist at process start', () => {
  const root = fileURLToPath(new URL('../../..', import.meta.url))

  /** An entry point as the production images run it, with the platform API on, no allowlist, a database nothing listens on and nothing inherited from this shell. */
  function run(entry: string): Promise<{ code: number | null; stderr: string }> {
    const env = { PATH: process.env.PATH, HOME: process.env.HOME, NODE_ENV: 'production', ...serviceEnv(), ...base(), CONTROL_DATABASE_URL: 'postgres://liwan@127.0.0.1:1/unused' }
    return new Promise((resolve, reject) => {
      const child = spawn(process.execPath, ['--import', 'tsx', entry], { cwd: root, env: env as NodeJS.ProcessEnv, stdio: ['ignore', 'ignore', 'pipe'], timeout: 90_000 })
      let stderr = ''
      child.stderr.on('data', data => { stderr += data })
      child.on('error', reject)
      child.on('close', code => resolve({ code, stderr }))
    })
  }

  it('stops the control API before it reaches the database, naming the variable', async () => {
    const { code, stderr } = await run('src/main.ts')
    expect(stderr).toContain('PLATFORM_API_ALLOWED_ADDRESSES is required in production')
    expect(stderr).not.toContain('ECONNREFUSED')
    expect(code).toBe(1)
  }, 120_000)

  it('lets the control-admin CLI past its configuration to the database', async () => {
    const { code, stderr } = await run('src/admin.ts')
    expect(stderr).toContain('ECONNREFUSED')
    expect(stderr).not.toContain('PLATFORM_API_ALLOWED_ADDRESSES')
    expect(code).toBe(1)
  }, 120_000)
})

describe('platform in the service configuration', () => {
  afterEach(() => { vi.unstubAllEnvs() })
  /** serviceEnv plus the given variables; everything else that could change the result is cleared. */
  function stubServiceEnv(platform: Record<string, string | undefined>) {
    const values: Record<string, string | undefined> = {
      ...serviceEnv(),
      CONTROL_HOST: undefined, CONTROL_MIGRATION_DATABASE_URL: undefined, CUSTOMER_COMMERCIAL_ISSUER: undefined, CUSTOMER_COMMERCIAL_SERVICE_KEY: undefined,
      INTERNAL_EFFECT_KEY: undefined, ADMIN_SECRET_KEYS: undefined, ADMIN_SECRET_KEY_ID: undefined, PLATFORM_API_ALLOWED_ADDRESSES: undefined, ...platform,
    }
    for (const [name, value] of Object.entries(values)) vi.stubEnv(name, value)
  }

  it('carries the platform identity when both variables are set', () => {
    const env = base()
    stubServiceEnv(env)
    expect(getConfig().platform).toEqual({ issuer: env.PLATFORM_SERVICE_ISSUER, key: env.PLATFORM_SERVICE_KEY })
  })

  it('loads in production without an allowlist, as the CLI and the workers read it', () => {
    stubServiceEnv({ ...base(), NODE_ENV: 'production' })
    expect(getConfig().platform).not.toHaveProperty('allowlist')
  })

  it('has no platform when both are unset', () => {
    stubServiceEnv({ PLATFORM_SERVICE_ISSUER: undefined, PLATFORM_SERVICE_KEY: undefined })
    expect(getConfig()).not.toHaveProperty('platform')
  })
})
