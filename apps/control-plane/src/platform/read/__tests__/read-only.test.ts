import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { readOnlyPool } from './read-only-pool.js'

// The write guard of `platform/__tests__/no-deletion-start-or-restore.test.ts` exempts every route mounted from `read/`, so this file is
// what keeps a write out of it: a source check on every file of `read/`, and a pool that refuses a write for the live tests of each family.
const readRoot = join(import.meta.dirname, '..')

const sources = readdirSync(readRoot, { withFileTypes: true }).filter(entry => entry.isFile() && entry.name.endsWith('.ts')).map(entry => join(readRoot, entry.name))

const WRITE_SQL = /\b(?:INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b/i
const DDL_SQL = /\b(?:TRUNCATE|ALTER|CREATE|DROP)\s/
// The writers a read model must never reach: queueing, deletion withdrawal, the platform audit writer (only `platform/http.ts` calls it) and transactions.
const WRITER_NAMES = ['enqueue', 'enqueueSharedJob', 'withdrawDeletion', 'recordPlatformCall', 'transaction', 'grantPlatformActor', 'revokePlatformActor']
// The modules outside `read/` a read model may import: readers, and `lifecycle.js` for its error class. A new import is a decision to make here.
const ALLOWED_IMPORTS = [
  '../../audit-feed.js', '../../commercial/lifecycle.js', '../../operation-feed.js', '../../service-health.js', '../../shared/backup-list.js', '../../shared/backup-status.js',
  '../../shared/onboarding.js', '../routes.js',
]
const relativeImports = (text: string) => [...text.matchAll(/from\s+'(\.[^']*)'/g)].map(match => match[1]!).filter(path => !path.startsWith('./'))

describe('the platform read models stay read-only', () => {
  it('scans every source file of read/', () => {
    expect(sources.map(path => path.slice(readRoot.length + 1)).sort()).toEqual([
      'audit.ts', 'backups.ts', 'common.ts', 'demos.ts', 'health.ts', 'index.ts', 'operations.ts', 'releases.ts', 'report-file.ts', 'sources.ts', 'workspaces.ts',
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
    expect(relativeImports(text).filter(path => !ALLOWED_IMPORTS.includes(path))).toEqual([])
  })

  it('the read-only pool refuses writes, writable CTEs, locks and transactions, and lets reads through', async () => {
    const calls: string[] = []
    const stub = { query: async (text: string) => { calls.push(text); return { rows: [] } } } as unknown as Pool
    const { pool } = readOnlyPool(stub)
    await pool.query('SELECT 1')
    await pool.query('WITH found AS (SELECT updated_at FROM operations) SELECT * FROM found')
    for (const bad of ['INSERT INTO tenants(id) VALUES(1)', 'UPDATE tenants SET name=1', 'DELETE FROM tenants', 'WITH x AS (DELETE FROM tenants RETURNING id) SELECT * FROM x', 'SELECT * FROM tenants FOR UPDATE', 'TRUNCATE tenants', 'CREATE TABLE x(a int)']) {
      expect(() => pool.query(bad), bad).toThrow()
    }
    expect(() => pool.connect()).toThrow()
    expect(calls).toHaveLength(2)
  })
})
