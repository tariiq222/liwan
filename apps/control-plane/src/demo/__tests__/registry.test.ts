import { randomUUID } from 'node:crypto'
import { mkdir, mkdtemp, readdir, readFile, stat, unlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Pool, PoolClient } from 'pg'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { demoRegistryPath, publishRegistry, registryIsStale, type LeasedTransaction } from '../registry.js'

// The real file system, with the two steps that change what a reader sees written down in order.
const steps = vi.hoisted(() => [] as string[])
vi.mock('node:fs/promises', async importOriginal => {
  const actual = await importOriginal<typeof import('node:fs/promises')>()
  return {
    ...actual,
    rename: async (from: string, to: string) => { steps.push('replace'); await actual.rename(from, to) },
    unlink: async (path: string) => { if (path.endsWith('.pending')) steps.push('open'); await actual.unlink(path) },
  }
})

// The reader of the published file. A plain import would pull the web app's sources into this package's type check.
const readerModule = new URL('../../../../web/server/utils/tenantRegistry.ts', import.meta.url).href
const { validateRegistry, readTenantRegistry } = await import(readerModule) as { validateRegistry(value: unknown): unknown; readTenantRegistry(path: string): { targets: unknown[] } }

const EMPTY = '{"schemaVersion":1,"snapshotRevision":0,"targets":[]}'
const target = (id: string) => ({ host: `demo-${id}.liwanos.example.test`, tenantId: `demo_${id}`, database: `liwan_demo_${id}`, filestore: `liwan_demo_${id}`, enabled: true, registryRevision: 1 })
const [ONE, TWO] = ['0123456789ab', 'fedcba987654'] as const

describe('demo registry file', () => {
  let path: string, demos: string[], revision: number, recorded: string[][]
  beforeEach(async () => {
    const directory = join(await mkdtemp(join(tmpdir(), 'liwan-demo-registry-')), 'demo-registry')
    await mkdir(directory)
    path = join(directory, 'registry.json')
    demos = []; revision = 6; recorded = []
  })
  /** Answers the query for the hosts that should be open; everything else of the database is the live suites' subject. */
  const pool = { query: async () => ({ rows: demos.map(id => ({ host: target(id).host, tenant_id: target(id).tenantId, database_name: target(id).database })) }) } as unknown as Pool
  const client = { query: async (sql: string, values?: unknown[]) => {
    if (sql.includes('demo_registry_state')) return { rows: [{ revision: String(++revision) }] }
    if (sql.startsWith('UPDATE demo_sessions')) recorded.push(values![0] as string[])
    return { rows: [], rowCount: 0 }
  } } as unknown as PoolClient
  const leased: LeasedTransaction = action => action(client)
  const publish = (...ids: string[]) => { demos = ids; return publishRegistry(pool, path, leased) }
  const text = () => readFile(path, 'utf8')

  it('writes exactly what the edge reads, world-readable, with no barrier left', async () => {
    await publish(ONE)
    expect(await text()).toBe(JSON.stringify({ schemaVersion: 1, snapshotRevision: 7, targets: [target(ONE)] }))
    expect((await stat(path)).mode & 0o777).toBe(0o644)
    expect(await readdir(join(path, '..'))).toEqual(['registry.json'])
    expect(validateRegistry(JSON.parse(await text()))).toEqual(JSON.parse(await text()))
    expect(recorded).toEqual([[target(ONE).host]])
  })

  it('goes back to revision 0 when the last demo ends', async () => {
    await publish(ONE)
    await publish()
    expect(await text()).toBe(EMPTY)
    expect(() => validateRegistry(JSON.parse(EMPTY))).not.toThrow()
    expect(recorded.at(-1)).toEqual([])
  })

  it('never changes a sibling when another demo starts or ends', async () => {
    await publish(ONE)
    await publish(ONE, TWO)
    expect(readTenantRegistry(path).targets).toEqual([target(ONE), target(TWO)])
    await publish(TWO)
    expect(readTenantRegistry(path).targets).toEqual([target(TWO)])
  })

  it('leaves a file that already says it alone, but still records it', async () => {
    await publish(ONE)
    const before = await stat(path)
    await publish(ONE)
    expect(await stat(path)).toEqual(before)
    expect(revision).toBe(7)
    expect(recorded).toHaveLength(2)
  })

  it('keeps the barrier of a publisher that died until its own file is in place, and removes what it left', async () => {
    await publish(ONE)
    await writeFile(`${path}.pending`, '{"snapshotRevision":3}')
    await writeFile(`${path}.${randomUUID()}.tmp`, 'half a file')
    await writeFile(`${path}.keep`, 'not a leftover')
    expect(() => readTenantRegistry(path)).toThrow('tenant_registry_unavailable')
    expect(await registryIsStale(pool, path)).toBe(true)
    steps.length = 0
    await publish(TWO)
    expect(steps).toEqual(['replace', 'open'])
    expect((await readdir(join(path, '..'))).sort()).toEqual(['registry.json', 'registry.json.keep'])
    expect(readTenantRegistry(path).targets).toEqual([target(TWO)])
  })

  it.each([
    ['is not JSON', 'half a fi'],
    ['has another shape', '{"targets":[]}'],
    ['binds a host to another demo', JSON.stringify({ schemaVersion: 1, snapshotRevision: 4, targets: [{ ...target(ONE), database: target(TWO).database }] })],
    ['names a tenant that is not a demo', JSON.stringify({ schemaVersion: 1, snapshotRevision: 4, targets: [{ ...target(ONE), tenantId: 'customer' }] })],
    ['is empty under another revision', '{"schemaVersion":1,"snapshotRevision":4,"targets":[]}'],
  ])('replaces a file that %s', async (_name, content) => {
    await writeFile(path, content)
    expect(await registryIsStale(pool, path)).toBe(true)
    await publish()
    expect(await text()).toBe(EMPTY)
  })

  it('records nothing when the file that was read back is not the one it wrote', async () => {
    demos = [ONE]
    let asked = 0
    // The second host is no demo host, so the file cannot be read back as a registry.
    const strange = { query: async () => ({ rows: [{ host: 'customer.liwanos.example.test', tenant_id: 'customer', database_name: `call_${++asked}` }] }) } as unknown as Pool
    await expect(publishRegistry(strange, path, leased)).rejects.toMatchObject({ code: 'demo_registry_mismatch' })
    expect(recorded).toEqual([])
  })

  it('takes a missing file for no demos', async () => {
    expect(await registryIsStale(pool, path)).toBe(false)
    demos = [ONE]
    expect(await registryIsStale(pool, path)).toBe(true)
    await publish(ONE)
    await unlink(path)
    expect(await registryIsStale(pool, path)).toBe(true)
  })

  it('lives in the state directory unless the operator names another place', () => {
    const runtime = { schemaVersion: 1 as const, projectName: 'liwan-saas-demo', composeFile: '/c', envFile: '/e', stateDir: '/srv/state', domainSuffix: 'example.test' }
    expect(demoRegistryPath({}, runtime)).toBe('/srv/state/demo-registry/registry.json')
    expect(demoRegistryPath({ demoRegistryPath: '/elsewhere/registry.json' }, runtime)).toBe('/elsewhere/registry.json')
  })
})
