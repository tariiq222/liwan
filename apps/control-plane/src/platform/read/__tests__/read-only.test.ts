import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { readOnlyPool } from './read-only-pool.js'

// The write guard of `platform/__tests__/no-deletion-start-or-restore.test.ts` exempts every route mounted from `read/`, so this file is
// what keeps a write out of it: a source check on every file of `read/`, and the guarded pool that `read-only.live.test.ts` runs every
// route of `READ_ROUTES` on.
const readRoot = join(import.meta.dirname, '..')

const sources = readdirSync(readRoot, { withFileTypes: true }).filter(entry => entry.isFile() && entry.name.endsWith('.ts')).map(entry => join(readRoot, entry.name))

const WRITE_SQL = /\b(?:INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b/i
const DDL_SQL = /\b(?:TRUNCATE|ALTER|CREATE|DROP)\s/
// The writers a read model must never reach: queueing, deletion withdrawal, the platform audit writer (only `platform/http.ts` calls it) and transactions.
const WRITER_NAMES = ['enqueue', 'enqueueSharedJob', 'withdrawDeletion', 'recordPlatformCall', 'transaction', 'grantPlatformActor', 'revokePlatformActor']
// What a read model may import from outside `read/`, by module and by name. Some of these modules also export writers (`shared/onboarding.js`
// starts provisioning, `service-health.js` records health), so a module is not admitted as a whole: a new name is a decision to make here.
const ALLOWED_IMPORTS: Record<string, readonly string[]> = {
  '../../audit-feed.js': ['contains', 'listAudit'],
  '../../billing-source/mapping.js': ['loadMapping'],
  // One SELECT over the tenant's jobs; `subscriptions.live.test.ts` runs it on the guarded read-only pool.
  '../../billing-source/releases.js': ['lastDeliveryError'],
  '../../commercial/attention.js': ['attention'],
  '../../commercial/catalog-releases.js': ['latestPublishedRelease'],
  '../../commercial/lifecycle.js': ['CommercialHttpError'],
  // Shared bounded demo projection; it runs SELECT only and is also exercised with the guarded read-only pool.
  '../../demo/read.js': ['listDemoSessions'],
  '../../operation-feed.js': ['allOperationCounts', 'allOperations', 'sharedOperationDetail', 'withTenantLabels'],
  '../../service-health.js': ['readHealth'],
  '../../shared/backup-list.js': ['listSharedBackups'],
  '../../shared/backup-status.js': ['listBackupStatus'],
  '../../shared/onboarding.js': ['sharedProvisioningProgress'],
}
const IMPORT_FROM_OUTSIDE = /import\s+(type\s+)?(\{[^}]*\}|[\w*\s]+)\s*from\s*'(\.\.[^']*)'/g
/** Every value import from a module outside `read/`, as `module:name`; a type import is erased and reaches nothing at run time. */
function valueImports(text: string): string[] {
  return [...text.matchAll(IMPORT_FROM_OUTSIDE)].filter(match => !match[1]).flatMap(match => {
    const names = match[2]!.startsWith('{') ? match[2]!.slice(1, -1).split(',').map(name => name.trim().replace(/^type\s+/, '')).filter(Boolean) : [match[2]!.trim()]
    return names.map(name => `${match[3]}:${name}`)
  })
}
const allowedImports = Object.entries(ALLOWED_IMPORTS).flatMap(([module, names]) => names.map(name => `${module}:${name}`))

describe('the platform read models stay read-only', () => {
  it('scans every source file of read/', () => {
    expect(sources.map(path => path.slice(readRoot.length + 1)).sort()).toEqual([
      'attention.ts', 'audit.ts', 'backups.ts', 'common.ts', 'demos.ts', 'health.ts', 'index.ts', 'operations.ts', 'releases.ts', 'report-file.ts', 'sources.ts', 'subscriptions.ts', 'workspaces.ts',
    ])
  })

  it.each(sources.map(path => [path.slice(readRoot.length + 1), path] as const))('%s holds no write statement', (_name, path) => {
    const text = readFileSync(path, 'utf8')
    expect(text.match(WRITE_SQL)).toBeNull()
    expect(text.match(DDL_SQL)).toBeNull()
  })

  it.each(sources.map(path => [path.slice(readRoot.length + 1), path] as const))('%s imports no writer', (_name, path) => {
    const text = readFileSync(path, 'utf8')
    for (const name of WRITER_NAMES) expect(new RegExp(`\\b${name}\\b`).test(text), name).toBe(false)
    expect(valueImports(text).filter(name => !allowedImports.includes(name))).toEqual([])
  })

  it('lists no import that no file makes', () => {
    const used = new Set(sources.flatMap(path => valueImports(readFileSync(path, 'utf8'))))
    expect(allowedImports.filter(name => !used.has(name))).toEqual([])
  })

  it('the read-only pool refuses writes, writable CTEs, locks and transactions, and lets reads through', async () => {
    const calls: string[] = []
    const stub = { query: async (text: string) => { calls.push(text); return { rows: [] } } } as unknown as Pool
    const { pool, violations } = readOnlyPool(stub)
    await pool.query('SELECT 1')
    await pool.query('WITH found AS (SELECT updated_at FROM operations) SELECT * FROM found')
    const bad = [
      'INSERT INTO tenants(id) VALUES(1)', 'UPDATE tenants SET name=1', 'DELETE FROM tenants', 'WITH x AS (DELETE FROM tenants RETURNING id) SELECT * FROM x',
      'SELECT * FROM tenants FOR UPDATE', 'SELECT * FROM tenants FOR SHARE', 'SELECT * FROM tenants FOR NO KEY UPDATE', 'SELECT * FROM tenants FOR KEY SHARE',
      'SELECT id INTO copy FROM tenants', 'SELECT nextval(\'seq\')', 'SELECT setval(\'seq\', 1)', 'SELECT pg_advisory_lock(1)', 'SELECT pg_advisory_xact_lock(1)',
      'SELECT pg_try_advisory_lock(1)', 'SELECT lo_create(0)', 'SELECT lo_unlink(1)', 'TRUNCATE tenants', 'CREATE TABLE x(a int)', 'EXPLAIN ANALYZE DELETE FROM tenants',
    ]
    for (const statement of bad) {
      expect(() => pool.query(statement), statement).toThrow()
    }
    expect(() => pool.connect()).toThrow()
    expect(calls).toHaveLength(2)
    expect(violations).toHaveLength(bad.length + 1)
  })
})
