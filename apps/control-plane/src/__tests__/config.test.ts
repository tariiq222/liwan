import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { getConfig } from '../config.js'

// Regression coverage for the exported getConfig() contract only. These tests
// read process.env and never open a database connection, so they run without
// CONTROL_TEST_DATABASE_URL and without PostgreSQL.
//
// This suite owns exactly the variables getConfig reads: it clears them before
// every test and restores the pre-suite values afterwards, so it cannot leak
// configuration into another test file. CONTROL_TEST_DATABASE_URL is
// deliberately never touched: it belongs to the skipped PostgreSQL integration
// suite.
const NETWORK_EFFECT_SECRETS = ['LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY', 'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY', 'LIWAN_TELEPHONY_ADMIN_TOKEN', 'LIWAN_TELEPHONY_AGENT_URL']

const CONFIG_KEYS: readonly string[] = [
  ...NETWORK_EFFECT_SECRETS,
  'LIWAN_EFFECT_SOCKET',
  'LIWAN_EFFECT_NETWORK_SOCKET',
  'LIWAN_BACKUP_SOCKET',
  'CONTROL_INSTALLATION_ID',
  'CONTROL_SERVICE_KEY',
  'CONTROL_DATABASE_URL',
  'CONTROL_MIGRATION_DATABASE_URL',
  'PAYMENT_TOKEN_KEYS',
  'PAYMENT_TOKEN_KEY_ID',
  'ADMIN_SECRET_KEYS',
  'ADMIN_SECRET_KEY_ID',
  'ADMIN_RP_ID',
  'ADMIN_ORIGIN',
  'LIWAN_CLI_INVENTORY',
  'LIWAN_MANAGED_INVENTORY',
  'LIWAN_TENANT_REGISTRY_PATH',
  'LIWAN_AI_PLATFORM_PROVIDER_PATH',
  'LIWAN_CLI_STATE_DIR',
  'LIWAN_REPOSITORY_ROOT',
  'CONTROL_HOST',
  'CONTROL_PORT',
  'CONTROL_TLS_KEY',
  'CONTROL_TLS_CERT',
  'LIWAN_CLI_PYTHON',
  'CUSTOMER_COMMERCIAL_SERVICE_KEY',
  'INTERNAL_EFFECT_KEY',
  'INTERNAL_EFFECT_URL',
  'INTERNAL_EFFECT_CA',
  'INTERNAL_EFFECT_HOST',
  'INTERNAL_EFFECT_PORT',
  'INTERNAL_EFFECT_TLS_KEY',
  'INTERNAL_EFFECT_TLS_CERT',
  'LIWAN_FOUNDING_ENABLED',
]

const REQUIRED_KEYS: readonly string[] = [
  'CONTROL_INSTALLATION_ID',
  'CONTROL_SERVICE_KEY',
  'CONTROL_DATABASE_URL',
  'LIWAN_CLI_INVENTORY',
  'LIWAN_CLI_STATE_DIR',
  'LIWAN_REPOSITORY_ROOT',
]

const PATH_KEYS: readonly string[] = ['LIWAN_CLI_INVENTORY', 'LIWAN_CLI_STATE_DIR', 'LIWAN_REPOSITORY_ROOT']

const BASE_ENV: Readonly<Record<string, string>> = {
  CONTROL_INSTALLATION_ID: 'vendor-installation',
  CONTROL_SERVICE_KEY: 's'.repeat(32),
  PAYMENT_TOKEN_KEYS: `k1:${'p'.repeat(32)}`,
  PAYMENT_TOKEN_KEY_ID: 'k1',
  CONTROL_DATABASE_URL: 'postgres://control:placeholder@127.0.0.1:5432/liwan_control',
  LIWAN_CLI_INVENTORY: '/srv/liwan/inventory.json',
  LIWAN_CLI_STATE_DIR: '/srv/liwan/state',
  LIWAN_REPOSITORY_ROOT: '/srv/liwan/repo',
}

const original = new Map<string, string | undefined>()

function clearConfigEnv(): void {
  for (const name of CONFIG_KEYS) delete process.env[name]
}

// Applies a complete configuration (defaults plus overrides). An override with
// value undefined means "this variable is absent".
function applyEnv(overrides: Record<string, string | undefined> = {}): void {
  clearConfigEnv()
  const env: Record<string, string | undefined> = { ...BASE_ENV, ...overrides }
  for (const [name, value] of Object.entries(env)) {
    if (value !== undefined) process.env[name] = value
  }
}

beforeAll(() => {
  for (const name of CONFIG_KEYS) original.set(name, process.env[name])
})

beforeEach(clearConfigEnv)

afterEach(clearConfigEnv)

afterAll(() => {
  for (const name of CONFIG_KEYS) {
    const value = original.get(name)
    if (value === undefined) delete process.env[name]
    else process.env[name] = value
    expect(process.env[name]).toBe(value)
  }
})

describe('payment token credentials', () => {
  it.each([
    [{ PAYMENT_TOKEN_KEYS: undefined, PAYMENT_TOKEN_KEY_ID: undefined }, /PAYMENT_TOKEN_KEYS/],
    [{ PAYMENT_TOKEN_KEYS: 'k1:short' }, /PAYMENT_TOKEN_KEYS/],
    [{ PAYMENT_TOKEN_KEY_ID: 'unknown' }, /PAYMENT_TOKEN_KEY_ID/],
    [{ ADMIN_SECRET_KEYS: `a1:${'p'.repeat(32)}`, ADMIN_SECRET_KEY_ID: 'a1', ADMIN_RP_ID: 'localhost', ADMIN_ORIGIN: 'http://localhost' }, /PAYMENT_TOKEN_KEYS/],
  ])('rejects missing, malformed, or reused credentials', (overrides, message) => {
    applyEnv(overrides)
    expect(() => getConfig()).toThrow(message)
  })
})

describe('founding from a subscription', () => {
  it('stops a process whose flag is on without what founding needs, and leaves no trace while it is off', () => {
    applyEnv({ LIWAN_FOUNDING_ENABLED: 'true' })
    expect(() => getConfig()).toThrow(/^LIWAN_BILLING_SOURCE_MAPPING is required when LIWAN_FOUNDING_ENABLED is true$/)
    for (const LIWAN_FOUNDING_ENABLED of [undefined, 'false']) {
      applyEnv({ LIWAN_FOUNDING_ENABLED })
      expect(getConfig()).not.toHaveProperty('founding')
    }
  })
})

describe('required configuration', () => {
  for (const name of REQUIRED_KEYS) {
    it(`rejects a missing ${name}`, () => {
      applyEnv({ [name]: undefined })
      expect(() => getConfig()).toThrowError(`${name} is required`)
    })
  }

  it('refuses to start a service that holds the migration command\'s database URL', () => {
    applyEnv({ CONTROL_MIGRATION_DATABASE_URL: 'postgres://owner:placeholder@127.0.0.1:5432/liwan_control' })
    expect(() => getConfig()).toThrowError('CONTROL_MIGRATION_DATABASE_URL belongs to control-migrate')
  })

  it.each(NETWORK_EFFECT_SECRETS)('refuses to start a service that still holds %s, which now belongs to the network effect gate', name => {
    applyEnv({ [name]: 'old-host-value' })
    expect(() => getConfig()).toThrowError(`${name} belongs to the network effect gate and must not be set for a service`)
    applyEnv({ [name]: '' })
    expect(() => getConfig()).not.toThrow()
  })

  it('never puts the value of a network-gate secret in the refusal', () => {
    applyEnv({ LIWAN_TELEPHONY_ADMIN_TOKEN: 'super-secret-token-value-0123456789' })
    expect(() => getConfig()).toThrowError(/^(?!.*super-secret).*$/s)
  })

  it('reads the network effect socket as an absolute path', () => {
    applyEnv({ LIWAN_EFFECT_SOCKET: '/run/liwan-effect.sock', LIWAN_EFFECT_NETWORK_SOCKET: '/run/liwan-effect-network.sock' })
    expect(getConfig()).toMatchObject({ effectSocket: '/run/liwan-effect.sock', effectNetworkSocket: '/run/liwan-effect-network.sock' })
    applyEnv({ LIWAN_EFFECT_NETWORK_SOCKET: 'run/relative.sock' })
    expect(() => getConfig()).toThrowError('operator paths must be absolute')
  })

  it('reads the backup socket as an absolute path, and has none when it is unset', () => {
    applyEnv({ LIWAN_BACKUP_SOCKET: '/run/liwan-tenant-backup-now.sock' })
    expect(getConfig()).toMatchObject({ backupSocket: '/run/liwan-tenant-backup-now.sock' })
    applyEnv({ LIWAN_BACKUP_SOCKET: 'run/relative.sock' })
    expect(() => getConfig()).toThrowError('operator paths must be absolute')
    applyEnv()
    expect(getConfig()).not.toHaveProperty('backupSocket')
  })

  it('treats an empty required value as missing', () => {
    applyEnv({ CONTROL_INSTALLATION_ID: '' })
    expect(() => getConfig()).toThrowError('CONTROL_INSTALLATION_ID is required')
  })

  it('returns the complete validated configuration for a valid loopback setup', () => {
    applyEnv()
    expect(getConfig()).toEqual({
      installationId: 'vendor-installation',
      key: 's'.repeat(32),
      paymentTokenKeyring: { currentId: 'k1', secrets: new Map([['k1', Buffer.alloc(32, 'p')]]) },
      inventoryPath: '/srv/liwan/inventory.json',
      stateDir: '/srv/liwan/state',
      repositoryRoot: '/srv/liwan/repo',
      python: 'python3',
      databaseUrl: 'postgres://control:placeholder@127.0.0.1:5432/liwan_control',
      host: '127.0.0.1',
      port: 4179,
      tls: undefined,
    })
  })
})

describe('CONTROL_SERVICE_KEY strength', () => {
  it('rejects a key shorter than 32 bytes', () => {
    applyEnv({ CONTROL_SERVICE_KEY: 'a'.repeat(31) })
    expect(() => getConfig()).toThrowError('CONTROL_SERVICE_KEY must contain at least 32 bytes')
  })

  it('accepts exactly 32 bytes and returns the key unchanged', () => {
    applyEnv({ CONTROL_SERVICE_KEY: 'a'.repeat(32) })
    expect(getConfig().key).toBe('a'.repeat(32))
  })

  it('measures bytes rather than characters for a multibyte key', () => {
    applyEnv({ CONTROL_SERVICE_KEY: 'é'.repeat(15) })
    expect(() => getConfig()).toThrowError('CONTROL_SERVICE_KEY must contain at least 32 bytes')

    applyEnv({ CONTROL_SERVICE_KEY: 'é'.repeat(16) })
    expect(Buffer.byteLength('é'.repeat(16))).toBe(32)
    expect(getConfig().key).toBe('é'.repeat(16))
  })

  it('rejects an empty service key as missing', () => {
    applyEnv({ CONTROL_SERVICE_KEY: '' })
    expect(() => getConfig()).toThrowError('CONTROL_SERVICE_KEY is required')
  })
})

describe('registry publication path', () => {
  it('accepts an explicitly configured absolute registry publication path', () => {
    applyEnv({ LIWAN_TENANT_REGISTRY_PATH: '/srv/liwan/registry/registry.json' })
    expect(getConfig()).toHaveProperty('tenantRegistryPath', '/srv/liwan/registry/registry.json')
  })
  it('rejects a relative registry publication path', () => {
    applyEnv({ LIWAN_TENANT_REGISTRY_PATH: 'registry.json' })
    expect(() => getConfig()).toThrow('operator paths must be absolute')
  })
})

describe('platform AI provider file path', () => {
  it('is optional, absolute when set, and read from LIWAN_AI_PLATFORM_PROVIDER_PATH', () => {
    applyEnv()
    expect(getConfig()).not.toHaveProperty('aiPlatformProviderPath')
    applyEnv({ LIWAN_AI_PLATFORM_PROVIDER_PATH: '/srv/liwan/ai/platform-provider.json' })
    expect(getConfig()).toHaveProperty('aiPlatformProviderPath', '/srv/liwan/ai/platform-provider.json')
    applyEnv({ LIWAN_AI_PLATFORM_PROVIDER_PATH: 'platform-provider.json' })
    expect(() => getConfig()).toThrow('operator paths must be absolute')
  })
})

describe('absolute operator paths', () => {
  for (const name of PATH_KEYS) {
    it(`rejects a relative ${name}`, () => {
      applyEnv({ [name]: 'relative/path' })
      expect(() => getConfig()).toThrowError('operator paths must be absolute')
    })

    it(`rejects an empty ${name}`, () => {
      applyEnv({ [name]: '' })
      expect(() => getConfig()).toThrowError(`${name} is required`)
    })
  }

  it('opts in to backup reports only with an absolute operator path', () => {
    applyEnv({ LIWAN_BACKUP_REPORT_DIR: 'relative/reports' })
    expect(() => getConfig()).toThrow('operator paths must be absolute')
    applyEnv({ LIWAN_BACKUP_REPORT_DIR: '/srv/liwan/backup-reports' })
    expect(getConfig().backupReportDir).toBe('/srv/liwan/backup-reports')
    applyEnv({ LIWAN_BACKUP_REPORT_DIR: '' })
    expect(getConfig().backupReportDir).toBeUndefined()
  })

  it('returns absolute operator paths unchanged', () => {
    applyEnv()
    const config = getConfig()
    expect(config.inventoryPath).toBe('/srv/liwan/inventory.json')
    expect(config.stateDir).toBe('/srv/liwan/state')
    expect(config.repositoryRoot).toBe('/srv/liwan/repo')
  })
})

describe('CONTROL_PORT validation', () => {
  it('defaults to 4179 when unset', () => {
    applyEnv()
    expect(getConfig().port).toBe(4179)
  })

  it('accepts the lowest and highest valid ports', () => {
    applyEnv({ CONTROL_PORT: '1' })
    expect(getConfig().port).toBe(1)

    applyEnv({ CONTROL_PORT: '65535' })
    expect(getConfig().port).toBe(65535)
  })

  for (const value of ['0', '65536', '-1', '4179.5', 'abc', '']) {
    it(`rejects CONTROL_PORT=${JSON.stringify(value)}`, () => {
      applyEnv({ CONTROL_PORT: value })
      expect(() => getConfig()).toThrowError('invalid CONTROL_PORT')
    })
  }
})

describe('host binding and TLS', () => {
  it('defaults to loopback 127.0.0.1 with no TLS material', () => {
    applyEnv()
    const config = getConfig()
    expect(config.host).toBe('127.0.0.1')
    expect(config.tls).toBeUndefined()
  })

  for (const host of ['127.0.0.1', '::1', 'localhost']) {
    it(`allows loopback host ${host} without TLS`, () => {
      applyEnv({ CONTROL_HOST: host })
      const config = getConfig()
      expect(config.host).toBe(host)
      expect(config.tls).toBeUndefined()
    })
  }

  for (const host of ['0.0.0.0', '10.0.0.5', '192.168.1.10', 'liwan.internal', '127.0.0.1 ']) {
    it(`requires TLS for non-loopback host ${JSON.stringify(host)}`, () => {
      applyEnv({ CONTROL_HOST: host })
      expect(() => getConfig()).toThrowError('HTTPS is required outside loopback')
    })
  }

  it('requires TLS when only the key is configured', () => {
    applyEnv({ CONTROL_HOST: '192.168.1.10', CONTROL_TLS_KEY: '/srv/liwan/tls/key.pem' })
    expect(() => getConfig()).toThrowError('HTTPS is required outside loopback')
  })

  it('requires TLS when only the certificate is configured', () => {
    applyEnv({ CONTROL_HOST: '192.168.1.10', CONTROL_TLS_CERT: '/srv/liwan/tls/cert.pem' })
    expect(() => getConfig()).toThrowError('HTTPS is required outside loopback')
  })

  it('requires TLS when both TLS variables are empty strings', () => {
    applyEnv({ CONTROL_HOST: '0.0.0.0', CONTROL_TLS_KEY: '', CONTROL_TLS_CERT: '' })
    expect(() => getConfig()).toThrowError('HTTPS is required outside loopback')
  })

  it('loads TLS material for a non-loopback bind when both files are readable', async () => {
    const directory = await mkdtemp(join(tmpdir(), 'liwan-control-config-'))
    try {
      const keyPath = join(directory, 'key.pem')
      const certPath = join(directory, 'cert.pem')
      await writeFile(keyPath, 'key-material')
      await writeFile(certPath, 'cert-material')

      applyEnv({ CONTROL_HOST: '0.0.0.0', CONTROL_TLS_KEY: keyPath, CONTROL_TLS_CERT: certPath })
      const config = getConfig()
      expect(config.host).toBe('0.0.0.0')
      expect(config.tls?.key.toString()).toBe('key-material')
      expect(config.tls?.cert.toString()).toBe('cert-material')
    } finally {
      await rm(directory, { recursive: true, force: true })
    }
  })

  it('loads TLS material on loopback when both files are configured', async () => {
    const directory = await mkdtemp(join(tmpdir(), 'liwan-control-config-'))
    try {
      const keyPath = join(directory, 'key.pem')
      const certPath = join(directory, 'cert.pem')
      await writeFile(keyPath, 'key-material')
      await writeFile(certPath, 'cert-material')

      applyEnv({ CONTROL_TLS_KEY: keyPath, CONTROL_TLS_CERT: certPath })
      const config = getConfig()
      expect(config.host).toBe('127.0.0.1')
      expect(config.tls?.key.toString()).toBe('key-material')
      expect(config.tls?.cert.toString()).toBe('cert-material')
    } finally {
      await rm(directory, { recursive: true, force: true })
    }
  })

  it('fails loudly instead of starting when TLS files cannot be read', () => {
    applyEnv({
      CONTROL_HOST: '0.0.0.0',
      CONTROL_TLS_KEY: '/nonexistent/liwan/key.pem',
      CONTROL_TLS_CERT: '/nonexistent/liwan/cert.pem',
    })
    expect(() => getConfig()).toThrowError()
  })
})

describe('safe defaults and returned shape', () => {
  it('defaults LIWAN_CLI_PYTHON to python3', () => {
    applyEnv()
    expect(getConfig().python).toBe('python3')
  })

  it('honours an explicit LIWAN_CLI_PYTHON', () => {
    applyEnv({ LIWAN_CLI_PYTHON: '/usr/bin/python3.12' })
    expect(getConfig().python).toBe('/usr/bin/python3.12')
  })

  it('returns exactly the documented configuration keys', () => {
    applyEnv()
    expect(Object.keys(getConfig()).sort()).toEqual([
      'customerCommercialIssuer',
      'customerCommercialServiceKey',
      'databaseUrl',
      'host',
      'installationId',
      'inventoryPath',
      'key',
      'managedInventoryPath',
      'paymentTokenKeyring',
      'port',
      'python',
      'repositoryRoot',
      'stateDir',
      'tls',
    ])
  })
})

describe('environment ownership', () => {
  it('re-reads process.env on every call and caches nothing', () => {
    applyEnv({ CONTROL_PORT: '4300' })
    expect(getConfig().port).toBe(4300)

    applyEnv({ CONTROL_PORT: '4400' })
    expect(getConfig().port).toBe(4400)

    clearConfigEnv()
    expect(() => getConfig()).toThrowError('CONTROL_INSTALLATION_ID is required')
  })

  it('leaves no configuration variables behind for the next test', () => {
    applyEnv({ CONTROL_HOST: '0.0.0.0' })
    expect(() => getConfig()).toThrowError('HTTPS is required outside loopback')

    clearConfigEnv()
    for (const name of CONFIG_KEYS) expect(process.env[name]).toBeUndefined()

    applyEnv()
    const config = getConfig()
    expect(config.host).toBe('127.0.0.1')
    expect(config.tls).toBeUndefined()
  })
})

describe('INTERNAL_EFFECT_KEY', () => {
  it('leaves the channel off when unset', () => {
    applyEnv()
    expect(getConfig().internalEffect).toBeUndefined()
  })
  it('rejects a key shorter than 32 bytes', () => {
    applyEnv({ INTERNAL_EFFECT_KEY: 'e'.repeat(31) })
    expect(() => getConfig()).toThrowError('INTERNAL_EFFECT_KEY must be distinct and contain at least 32 bytes')
  })
  it('rejects a key equal to CONTROL_SERVICE_KEY', () => {
    applyEnv({ INTERNAL_EFFECT_KEY: BASE_ENV.CONTROL_SERVICE_KEY })
    expect(() => getConfig()).toThrowError('INTERNAL_EFFECT_KEY must be distinct')
  })
  it('rejects a key equal to CUSTOMER_COMMERCIAL_SERVICE_KEY', () => {
    applyEnv({ CUSTOMER_COMMERCIAL_SERVICE_KEY: 'c'.repeat(32), INTERNAL_EFFECT_KEY: 'c'.repeat(32) })
    expect(() => getConfig()).toThrowError('INTERNAL_EFFECT_KEY must be distinct')
  })
  it('accepts a distinct key', () => {
    applyEnv({ INTERNAL_EFFECT_KEY: 'e'.repeat(32) })
    expect(getConfig().internalEffect).toEqual({ key: 'e'.repeat(32) })
  })
  it('requires https and an absolute CA for the caller side', () => {
    applyEnv({ INTERNAL_EFFECT_KEY: 'e'.repeat(32), INTERNAL_EFFECT_URL: 'http://effect-worker:4188', INTERNAL_EFFECT_CA: '/x/ca.pem' })
    expect(() => getConfig()).toThrowError('INTERNAL_EFFECT_URL must be https')
  })
  it('requires TLS material for the executor side', () => {
    applyEnv({ INTERNAL_EFFECT_KEY: 'e'.repeat(32), INTERNAL_EFFECT_HOST: '0.0.0.0' })
    expect(() => getConfig()).toThrowError('HTTPS is required for INTERNAL_EFFECT_HOST')
  })
})
