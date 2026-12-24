import { afterEach, describe, expect, it, vi } from 'vitest'
import { tenantRequest, tenantUpstreamHeaders } from '../tenantRequest'
import type { H3Event } from 'h3'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

afterEach(() => vi.unstubAllEnvs())
describe('explicit tenancy mode', () => {
  it('preserves dedicated behavior without needing a registry or token', () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    expect(tenantRequest({} as H3Event)).toBeNull()
    expect(tenantUpstreamHeaders({} as H3Event)).toEqual({})
  })
  it('rejects invalid modes rather than selecting a default database', () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'typo')
    expect(() => tenantRequest({} as H3Event)).toThrow('invalid_tenancy_mode')
  })
  it('shared rejects calls without the trusted private hop', () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
    expect(() => tenantRequest({ node: { req: { headers: { host: 'tenant.example.test' } } } } as unknown as H3Event)).toThrow('tenant_boundary_rejected')
  })
})

describe('restore and demo hosts', () => {
  const token = 't'.repeat(40)
  const tenant = { host: 'tenant.example.test', tenantId: 'tenant', database: 'tenant_db', filestore: 'tenant_db', enabled: true, registryRevision: 1 }
  const restore = { host: `r${'1'.repeat(32)}.restore.example.test`, tenantId: `r${'1'.repeat(32)}`, database: 'liwan_scratch_one', filestore: 'liwan_scratch_one', enabled: true, registryRevision: 1 }
  const publish = (name: string, ...targets: object[]) => {
    const path = join(mkdtempSync(join(tmpdir(), 'liwan-restore-request-')), name)
    writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: targets.length, targets }))
    return path
  }
  const requestFor = (host: string) => ({ context: {}, node: { req: { headers: { host, 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' } } } }) as unknown as H3Event
  const demoId = '0a1b2c3d4e5f'
  const demo = { host: `demo-${demoId}.example.test`, tenantId: `demo_${demoId}`, database: `liwan_demo_${demoId}`, filestore: `liwan_demo_${demoId}`, enabled: true, registryRevision: 1 }
  const refusal = (host: string) => { try { tenantRequest(requestFor(host)) } catch (error) { return error as { statusCode: number; message: string } } return undefined }
  const setup = (restorePath?: string) => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token)
    vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', publish('registry.json', tenant))
    if (restorePath !== undefined) vi.stubEnv('LIWAN_RESTORE_REGISTRY_PATH', restorePath)
  }
  it('resolves a restore host from the restore registry and a tenant host from the tenant registry', () => {
    setup(publish('registry.json', restore))
    expect(tenantRequest(requestFor(restore.host))?.database).toBe('liwan_scratch_one')
    expect(tenantRequest(requestFor(tenant.host))?.database).toBe('tenant_db')
  })
  it('refuses a restore host when no restore registry is configured or its file is missing', () => {
    setup()
    expect(() => tenantRequest(requestFor(restore.host))).toThrow('tenant_boundary_rejected')
    setup(join(tmpdir(), 'liwan-restore-request-missing', 'registry.json'))
    expect(() => tenantRequest(requestFor(restore.host))).toThrow('tenant_boundary_rejected')
  })
  it('never lets the restore registry answer a host outside the restore namespace', () => {
    setup(publish('registry.json', { ...restore, host: 'other.example.test' }))
    expect(() => tenantRequest(requestFor('other.example.test'))).toThrow('tenant_boundary_rejected')
  })
  it('resolves a demo host from the demo registry, for as many reads as one request makes', () => {
    setup()
    vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', publish('registry.json', demo))
    const event = requestFor(demo.host)
    expect(tenantRequest(event)).toEqual({ tenantId: demo.tenantId, database: demo.database, filestore: demo.filestore, registryRevision: 1, host: demo.host })
    expect(tenantRequest(event)?.database).toBe(demo.database)
    expect(tenantRequest(requestFor(tenant.host))?.database).toBe('tenant_db')
  })
  it('answers 403, never 503, when the demo registry is unset, missing, unpublished or malformed, and still serves the tenant', () => {
    setup()
    const path = publish('registry.json', demo)
    const broken = publish('registry.json', demo)
    writeFileSync(broken, '{ not json')
    writeFileSync(`${path}.pending`, '')
    for (const candidate of ['', join(tmpdir(), 'liwan-demo-request-missing', 'registry.json'), path, broken]) {
      vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', candidate)
      expect(refusal(demo.host)).toMatchObject({ statusCode: 403, message: 'tenant_boundary_rejected' })
      expect(tenantRequest(requestFor(tenant.host))?.database).toBe('tenant_db')
    }
    rmSync(`${path}.pending`)
    vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', path)
    expect(tenantRequest(requestFor(demo.host))?.database).toBe(demo.database)
  })
  it('serves from the demo registry only a target that is the demo its host names', () => {
    setup()
    for (const target of [{ ...demo, tenantId: 'tenant_other' }, { ...demo, database: 'tenant_db', filestore: 'tenant_db' }, { ...demo, enabled: false }]) {
      vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', publish('registry.json', target))
      expect(refusal(demo.host)).toMatchObject({ statusCode: 403 })
    }
    vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', publish('registry.json', { ...demo, host: 'other.example.test' }))
    expect(refusal('other.example.test')).toMatchObject({ statusCode: 403 })
  })
})
