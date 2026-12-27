import { describe, expect, it } from 'vitest'
import { isDemoHost, isDemoTarget, resolveTenantHost } from '../tenantHostResolver'

const targets = [
  { host: 'alpha.example.test', tenantId: 'tenant-a', database: 'liwan_a', filestore: 'files_a', enabled: true, registryRevision: 1 },
  { host: 'beta.example.test', tenantId: 'tenant-b', database: 'liwan_b', filestore: 'files_b', enabled: true, registryRevision: 1 },
]

describe('exact tenant Host resolver (synthetic only)', () => {
  it('resolves a canonical registered Host to exactly one database and filestore', () => {
    expect(resolveTenantHost('alpha.example.test', targets)).toEqual({ tenantId: 'tenant-a', database: 'liwan_a', filestore: 'files_a', registryRevision: 1 })
    expect(resolveTenantHost('BETA.EXAMPLE.TEST', targets)).toEqual({ tenantId: 'tenant-b', database: 'liwan_b', filestore: 'files_b', registryRevision: 1 })
  })

  it.each([undefined, '', 'gamma.example.test', 'alpha.example.test.evil.test', 'alpha.example.test.', 'alpha.example.test:443', 'alpha.example.test, beta.example.test', ' alpha.example.test', 'alpha.example.test\n', 'https://alpha.example.test', 'alpha.example.test/path', 'αlpha.example.test', '127.0.0.1'])('rejects unknown or malformed Host %s', (host) => {
    expect(() => resolveTenantHost(host, targets)).toThrow()
  })

  it('rejects disabled targets, ambiguous hosts and duplicate tenant identity', () => {
    expect(() => resolveTenantHost('alpha.example.test', [{ ...targets[0]!, enabled: false }])).toThrow()
    expect(() => resolveTenantHost('alpha.example.test', [targets[0]!, { ...targets[1]!, host: 'ALPHA.EXAMPLE.TEST' }])).toThrow()
    expect(() => resolveTenantHost('beta.example.test', [targets[0]!, { ...targets[1]!, tenantId: 'tenant-a' }])).toThrow()
  })

  it('rejects non-string identities and forged duplicate resource values', () => {
    expect(() => resolveTenantHost('alpha.example.test', [{ host: 'alpha.example.test', enabled: true, registryRevision: 1 } as typeof targets[number]])).toThrow()
    expect(() => resolveTenantHost('alpha.example.test', [{ ...targets[0]!, database: ['liwan_a'] as unknown as string }])).toThrow()
    expect(() => resolveTenantHost('alpha.example.test', [targets[0]!, { ...targets[1]!, database: ['liwan_a'] as unknown as string }])).toThrow()
    expect(() => resolveTenantHost('alpha.example.test', [{ ...targets[0]!, tenantId: ['tenant-a'] as unknown as string }])).toThrow()
    expect(() => resolveTenantHost('alpha.example.test', [{ ...targets[0]!, filestore: ['files_a'] as unknown as string }])).toThrow()
  })

  it('rejects Unicode compatibility folds and terminal newlines in a request or registry', () => {
    expect(() => resolveTenantHost('Kappa.example.test', [{ ...targets[0]!, host: 'kappa.example.test' }])).toThrow()
    expect(() => resolveTenantHost('alpha.example.test\n', [{ ...targets[0]!, host: 'alpha.example.test\n' }])).toThrow()
    expect(() => resolveTenantHost('alpha.example.test', [{ ...targets[0]!, host: 'alpha.example.test\n' }])).toThrow()
  })

  it('rejects invalid registry rows even if the requested Host looks valid', () => {
    expect(() => resolveTenantHost('alpha.example.test', [targets[0]!, { ...targets[1]!, database: 'liwan_a' }])).toThrow()
    expect(() => resolveTenantHost('alpha.example.test', [targets[0]!, { ...targets[1]!, host: 'bad/host' }])).toThrow()
    expect(() => resolveTenantHost('alpha.example.test', [targets[0]!, { ...targets[1]!, filestore: '../files' }])).toThrow()
  })
})

describe('demo workspace identity', () => {
  const id = '0a1b2c3d4e5f'
  const demo = { host: `demo-${id}.example.test`, tenantId: `demo_${id}`, database: `liwan_demo_${id}`, filestore: `liwan_demo_${id}` }

  it('knows a demo host by its exact shape, in any case', () => {
    for (const host of [demo.host, demo.host.toUpperCase(), `demo-${id}.sub.example.test`]) expect(isDemoHost(host)).toBe(true)
    for (const host of [undefined, 7, '', 'demo.example.test', `demo-${id}`, `demo-${id}.test`, `demo-${id}:443`, `demo-${id}.example.test:443`, `demo-${id}0.example.test`, `demo-${id.slice(1)}.example.test`, 'demo-0a1b2c3d4e5g.example.test', `x-demo-${id}.example.test`, `x.demo-${id}.example.test`, `${demo.host}\n`, `${demo.host}.`]) expect(isDemoHost(host)).toBe(false)
  })
  it('is a demo binding only when the same id names the host, tenant, database and filestore', () => {
    expect(isDemoTarget(demo)).toBe(true)
    const other = 'ffffffffffff'
    for (const wrong of [{ host: 'acme.example.test' }, { host: undefined }, { host: `demo-${other}.example.test` }, { tenantId: `demo_${other}` }, { tenantId: 'acme' }, { database: `liwan_demo_${other}` }, { filestore: `liwan_demo_${other}` }, { database: 'acme', filestore: 'acme' }]) {
      expect(isDemoTarget({ ...demo, ...wrong })).toBe(false)
    }
  })
})
